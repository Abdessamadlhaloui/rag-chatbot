
from typing import List, Dict, Any, Optional
from datetime import datetime
import logging
import asyncio
import json

import httpx

from core.config import settings
from services.embedding_service import EmbeddingService
from utils.text_processing import TextProcessor

logger = logging.getLogger(__name__)


class RAGService:
    def __init__(self, embedding_service: EmbeddingService = None):
        self.llm_provider = "arcee"
        self.model_name = getattr(settings, "ARCEE_MODEL", "auto")
        self.arcee_api_key = getattr(settings, "ARCEE_API_KEY", None)
        self.arcee_api_url = getattr(settings, "ARCEE_API_URL", "https://models.arcee.ai").rstrip("/")

        if not self.arcee_api_key:
            logger.warning("ARCEE_API_KEY is not configured. RAG service will not be able to call LLMs until configured.")

        self.embedding_service = embedding_service or EmbeddingService()
        self.text_processor = TextProcessor()

        self.similarity_threshold = getattr(settings, "RAG_SIMILARITY_THRESHOLD", 0.3)
        self.max_context_length = getattr(settings, "RAG_MAX_CONTEXT_LENGTH", 4000)
        self.top_k_documents = getattr(settings, "RAG_TOP_K_DOCUMENTS", 5)

        self.system_prompt = getattr(settings, "RAG_SYSTEM_PROMPT",
                                     "Tu es un assistant IA spécialisé dans l'analyse de documents. "
                                     "Réponds de manière précise et utile en utilisant le contexte fourni. "
                                     "Si aucun contexte pertinent n'est disponible, dis-le clairement.")
        self.context_prompt_template = getattr(settings, "RAG_HUMAN_PROMPT_TEMPLATE",
                                               "CONTEXTE:\n{context}\n\nQUESTION: {question}\n\n"
                                               "Instructions: Réponds à la question en utilisant uniquement les informations du contexte. "
                                               "Si le contexte ne contient pas l'information demandée, dis-le clairement.\n\nRÉPONSE:")

        self._model_ready = False
        self._initialization_lock = asyncio.Lock()

    # -------------------- Public: generate_response --------------------
    async def generate_response(
        self,
        query: str,
        user_id: int,
        conversation_id: Optional[int] = None,
        conversation_history: Optional[List[Dict[str, str]]] = None
    ) -> Dict[str, Any]:
        """
        Public method used by chat_service to compute an answer.
        Returns a dict { response, sources, confidence, timestamp, context_used, model_used, provider, debug_info, ... }
        """
        try:
            logger.info("🤖 RAG generating response for user_id=%s, query='%s...'", user_id, (query or "")[:60])
            if not self._model_ready:
                logger.info("🔄 RAG not ready, initializing...")
                await self.initialize()

            processed_query = await self._preprocess_query(query)
            relevant_docs = await self._retrieve_relevant_documents(processed_query, top_k=self.top_k_documents)
            context = await self._build_context(relevant_docs, processed_query)

            if conversation_history is None:
                conversation_history = []

            final_prompt = await self._build_final_prompt(processed_query, context, conversation_history)
            try:
                generated_response = await self._generate_with_llm(final_prompt)
                fallback_used = False
            except Exception as e:
                logger.warning("LLM generation failed, using fallback. Error: %s", e)
                generated_response = await self._generate_fallback_response(query)
                fallback_used = True

            response_data = {
                "response": generated_response,
                "sources": [doc.get("metadata") for doc in relevant_docs],
                "confidence": await self._calculate_confidence(relevant_docs),
                "timestamp": datetime.utcnow().isoformat(),
                "context_used": len(relevant_docs) > 0,
                "model_used": self.model_name,
                "provider": self.llm_provider,
                "fallback_used": fallback_used,
                "debug_info": {
                    "processed_query": processed_query,
                    "num_relevant_docs": len(relevant_docs),
                    "context_length": len(context),
                    "prompt_length": len(final_prompt)
                }
            }
            return response_data

        except Exception as e:
            logger.exception("❌ Error in RAG generate_response: %s", e)
            fallback_response = await self._generate_fallback_response(query)
            return {
                "response": fallback_response,
                "sources": [],
                "confidence": 0.0,
                "timestamp": datetime.utcnow().isoformat(),
                "context_used": False,
                "error": str(e),
                "fallback_used": True,
                "model_used": getattr(self, "model_name", "unknown"),
                "provider": getattr(self, "llm_provider", "unknown"),
            }

    # -------------------- Initialization & model discovery --------------------
    async def initialize(self):
        async with self._initialization_lock:
            if self._model_ready:
                return
            try:
                logger.info("🚀 Initializing RAG Service (Arcee)...")
                await self.embedding_service.initialize()
                await self._ensure_model_ready()
                if self._model_ready:
                    logger.info("✅ RAG Service initialized with model: %s", self.model_name)
                else:
                    logger.warning("⚠️ RAG Service not ready after initialization attempts (fallback enabled).")
            except Exception as e:
                logger.exception("❌ RAG Service initialization encountered an error: %s", e)
                self._model_ready = False

    async def _ensure_model_ready(self):
        if not self.arcee_api_key:
            raise Exception("ARCEE_API_KEY not set in settings")

        preferred_candidates = [self.model_name, "Arcee-Nova", "arcee-ai/arcee-agent", "auto"]
        for candidate in preferred_candidates:
            if not candidate:
                continue
            try:
                logger.info("🔍 Testing Arcee model '%s' at %s ...", candidate, self.arcee_api_url)
                out = await self._call_arcee(candidate, [{"role": "user", "content": "Connectivity test"}], max_tokens=16, temperature=0.0)
                if out and out.strip():
                    self.model_name = candidate
                    self._model_ready = True
                    logger.info("✅ Model '%s' accepted by provider", candidate)
                    return
            except Exception as e:
                logger.warning("Model '%s' test failed: %s", candidate, str(e))

        try:
            available = await self._list_arcee_models()
            logger.info("ℹ️ Available models for this account: %s", available[:10])
            for good in ["Arcee-Nova", "arcee-ai/arcee-agent", "auto"]:
                if good in available:
                    try:
                        out = await self._call_arcee(good, [{"role": "user", "content": "Connectivity test"}], max_tokens=16, temperature=0.0)
                        if out and out.strip():
                            self.model_name = good
                            self._model_ready = True
                            logger.info("✅ Selected fallback model '%s' from provider list", good)
                            return
                    except Exception:
                        continue
            if available:
                for candidate in available:
                    try:
                        out = await self._call_arcee(candidate, [{"role": "user", "content": "Connectivity test"}], max_tokens=16, temperature=0.0)
                        if out and out.strip():
                            self.model_name = candidate
                            self._model_ready = True
                            logger.info("✅ Selected provider-first model '%s'", candidate)
                            return
                    except Exception:
                        continue
        except Exception as e:
            logger.warning("Could not list models from provider: %s", e)

        self._model_ready = False
        logger.warning("No Arcee model could be initialized (RAG will return fallback responses).")

    async def _list_arcee_models(self) -> List[str]:
        if not self.arcee_api_key:
            raise Exception("ARCEE_API_KEY not configured")

        endpoint = f"{self.arcee_api_url}/v1/models"
        headers = {"Authorization": f"Bearer {self.arcee_api_key}", "Content-Type": "application/json"}

        logger.debug("→ Listing models from %s", endpoint)
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(endpoint, headers=headers)
            if resp.status_code == 200:
                try:
                    payload = resp.json()
                    if isinstance(payload, dict) and "models" in payload and isinstance(payload["models"], list):
                        results = []
                        for m in payload["models"]:
                            if isinstance(m, dict):
                                if m.get("id"):
                                    results.append(m["id"])
                                elif m.get("name"):
                                    results.append(m["name"])
                                else:
                                    results.append(json.dumps(m, ensure_ascii=False))
                            else:
                                results.append(str(m))
                        return results
                    if isinstance(payload, list):
                        return [ (m.get("id") if isinstance(m, dict) and m.get("id") else (m.get("name") if isinstance(m, dict) else str(m))) for m in payload ]
                    return [str(payload)]
                except Exception as e:
                    logger.warning("Failed parsing models list JSON: %s", e)
                    raise
            else:
                try:
                    body = resp.json()
                except Exception:
                    body = await resp.text()
                raise Exception(f"Failed listing models: status={resp.status_code} body={body}")

    # -------------------- LLM call wrapper --------------------
    async def _call_arcee(
        self,
        model: str,
        messages: List[Dict[str, str]],
        max_tokens: int = 512,
        temperature: float = 0.2,
        top_p: float = 0.9,
    ) -> str:
        if not self.arcee_api_key:
            raise Exception("ARCEE_API_KEY is not configured")

        endpoint = f"{self.arcee_api_url}/v1/chat/completions"
        payload = {
            "model": model or self.model_name or "auto",
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "top_p": top_p
        }
        headers = {"Authorization": f"Bearer {self.arcee_api_key}", "Content-Type": "application/json"}

        logger.debug("→ Arcee request to %s model=%s payload-keys=%s", endpoint, payload["model"], list(payload.keys()))
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
                status = resp.status_code
                try:
                    body_text = resp.text
                    if callable(body_text):
                        body_text = await body_text()
                except Exception:
                    try:
                        body_text = (await resp.aread()).decode("utf-8", errors="ignore")
                    except Exception:
                        body_text = "<unreadable response body>"

                logger.debug("← Arcee status=%s body-preview=%s", status, (body_text or "")[:400].replace("\n", " "))

                if status != 200:
                    try:
                        err_json = resp.json()
                    except Exception:
                        err_json = body_text
                    raise Exception(f"Arcee API error: status={status} body={err_json}")

                try:
                    data = resp.json()
                except Exception as e:
                    logger.warning("Arcee returned non-JSON success body: %s", e)
                    return body_text or ""

        except httpx.RequestError as e:
            logger.exception("❌ HTTP request to Arcee failed: %s", e)
            raise Exception(f"HTTP request failed: {e}")
        except Exception as e:
            logger.exception("❌ Arcee call failed: %s", e)
            raise

        try:
            if isinstance(data, dict):
                choices = data.get("choices")
                if choices and isinstance(choices, list) and len(choices) > 0:
                    first = choices[0]
                    if isinstance(first.get("message"), dict) and first["message"].get("content"):
                        return str(first["message"]["content"]).strip()
                    if first.get("content"):
                        return str(first.get("content")).strip()
                if data.get("text"):
                    return str(data.get("text")).strip()
                if data.get("content"):
                    return str(data.get("content")).strip()
            return json.dumps(data, ensure_ascii=False)
        except Exception as e:
            logger.exception("❌ Failed to parse Arcee response: %s", e)
            return body_text or f"Failed to parse response: {e}"

    async def _generate_with_llm(self, prompt: str) -> str:
        messages = [{"role": "user", "content": prompt}]
        try:
            generated_text = await self._call_arcee(
                model=self.model_name,
                messages=messages,
                max_tokens=getattr(settings, "OPENAI_MAX_TOKENS", 512),
                temperature=getattr(settings, "OPENAI_TEMPERATURE", 0.2),
                top_p=getattr(settings, "OPENAI_TOP_P", 0.9),
            )
            logger.info("✅ Generated response (len=%d)", len(generated_text or ""))
            return generated_text
        except Exception as e:
            logger.exception("❌ LLM (Arcee) generation error: %s", e)
            raise

    # -------------------- Fallbacks, search helpers --------------------
    async def _generate_fallback_response(self, query: str) -> str:
        q = (query or "").lower()
        if any(word in q for word in ["bonjour", "salut", "hello"]):
            return "Bonjour! Je suis votre assistant IA. (Réponse de secours — modèle indisponible)"
        if "aide" in q or "help" in q:
            return "Je suis là pour aider, mais le service LLM est momentanément indisponible. Réessayez plus tard."
        return ("Désolé, le service d'IA est momentanément indisponible. "
                "Votre requête a été reçue mais ne peut être traitée pour l'instant.")

    async def _preprocess_query(self, query: str) -> str:
        try:
            cleaned_query = self.text_processor.clean_text(query)
            language = self.text_processor.detect_language(cleaned_query)
            logger.debug("Query preprocessing: '%s' -> '%s' (lang=%s)", query, cleaned_query, language)
            return cleaned_query
        except Exception as e:
            logger.warning("Query preprocessing failed: %s", e)
            return (query or "").strip()

    async def _retrieve_relevant_documents(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        try:
            results = await self.embedding_service.search_similar_documents(
                query=query,
                top_k=top_k,
                threshold=self.similarity_threshold,
                filter_metadata=None
            )
            relevant_docs = []
            for i, r in enumerate(results):
                if r.get("similarity_score", 0) >= self.similarity_threshold:
                    relevant_docs.append({
                        "content": r.get("content", ""),
                        "similarity_score": r.get("similarity_score", 0),
                        "metadata": {
                            "document_id": r.get("document_id"),
                            "source_file": r.get("source_file", "Unknown"),
                            "chunk_index": r.get("chunk_index", 0),
                            "confidence": r.get("similarity_score", 0)
                        }
                    })
            return relevant_docs
        except Exception as e:
            logger.exception("❌ Error retrieving relevant documents: %s", e)
            return []

    async def _build_context(self, relevant_docs: List[Dict[str, Any]], query: str) -> str:
        if not relevant_docs:
            return "Aucun document pertinent trouvé dans la base de connaissances."
        parts = []
        cur_len = 0
        for i, doc in enumerate(relevant_docs, 1):
            part = f"\nDocument {i} (Similarité: {doc['similarity_score']:.2f}):\nSource: {doc['metadata']['source_file']}\nContenu: {doc['content']}\n---\n"
            if cur_len + len(part) > self.max_context_length:
                logger.warning("Context length limit reached (%d). Truncating.", self.max_context_length)
                break
            parts.append(part)
            cur_len += len(part)
        return "CONTEXTE DE LA BASE DE CONNAISSANCES:\n" + "".join(parts)

    async def _build_final_prompt(self, query: str, context: str, conversation_history: List[Dict[str, str]]) -> str:
        prompt_parts = [self.system_prompt]
        if conversation_history:
            prompt_parts.append("\nHISTORIQUE DE CONVERSATION:")
            for msg in conversation_history[-4:]:
                role = "Utilisateur" if msg.get("role") == "user" else "Assistant"
                prompt_parts.append(f"{role}: {msg.get('content','')[:200]}")
        prompt_parts.append(self.context_prompt_template.format(context=context, question=query))
        final_prompt = "\n".join(prompt_parts)
        logger.debug("Final prompt length: %d", len(final_prompt))
        return final_prompt

    async def _calculate_confidence(self, relevant_docs: List[Dict[str, Any]]) -> float:
        if not relevant_docs:
            return 0.0
        total, weighted = 0.0, 0.0
        for i, doc in enumerate(relevant_docs):
            w = 1.0 / (i + 1)
            s = doc.get("similarity_score", 0)
            weighted += s * w
            total += w
        return round((weighted / total) if total > 0 else 0.0, 3)

    async def search_documents(self, query: str, limit: int = 10, similarity_threshold: float = None) -> List[Dict[str, Any]]:
        similarity_threshold = similarity_threshold or self.similarity_threshold
        processed_query = await self._preprocess_query(query)
        try:
            results = await self.embedding_service.search_similar_documents(
                query=processed_query,
                top_k=limit,
                threshold=similarity_threshold,
                filter_metadata=None
            )
            return [
                {
                    "document_id": doc.get("document_id"),
                    "source_file": doc.get("source_file", "Unknown"),
                    "content": doc["content"],
                    "similarity_score": doc["similarity_score"],
                    "chunk_index": doc.get("chunk_index", 0)
                }
                for doc in results if doc["similarity_score"] >= similarity_threshold
            ]
        except Exception as e:
            logger.exception("Error in search_documents: %s", e)
            return []

    async def health_check(self) -> Dict[str, Any]:
        health_status = {
            "rag_service": "unknown",
            "model_ready": self._model_ready,
            "model_name": getattr(self, "model_name", "unknown"),
            "provider": getattr(self, "llm_provider", "unknown"),
            "embedding_service": "unknown",
            "issues": []
        }

        try:
            embedding_health = await self.embedding_service.health_check()
            health_status["embedding_service"] = "healthy" if embedding_health else "unhealthy"
            if not embedding_health:
                health_status["issues"].append("Embedding service unhealthy")
        except Exception as e:
            health_status["embedding_service"] = "unhealthy"
            health_status["issues"].append(f"Embedding health error: {e}")

        if not self._model_ready:
            health_status["rag_service"] = "unhealthy"
            health_status["issues"].append("Model not initialized")
            return health_status

        try:
            out = await self._call_arcee(self.model_name, [{"role": "user", "content": "Test"}], max_tokens=5, temperature=0.1)
            health_status["rag_service"] = "healthy" if out and out.strip() else "unhealthy"
            if health_status["rag_service"] == "unhealthy":
                health_status["issues"].append("Model test returned empty")
        except Exception as e:
            health_status["rag_service"] = "unhealthy"
            health_status["issues"].append(f"Model test error: {e}")

        return health_status
    

    # Add this method to your RAGService class in rag_service.py

async def _retrieve_relevant_documents(self, query: str, top_k: int = 5, conversation_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Improved document retrieval with conversation context and adaptive thresholding
    """
    try:
        # First, try to find documents from the current conversation with a lower threshold
        conversation_results = []
        if conversation_id:
            try:
                logger.info("🔍 Searching for conversation-specific documents (conv_id=%s)", conversation_id)
                conversation_results = await self.embedding_service.search_similar_documents(
                    query=query,
                    top_k=top_k,
                    threshold=0.01,  # Very low threshold for conversation context
                    filter_metadata={"conversation_id": str(conversation_id)}
                )
                logger.info("Found %d conversation-specific results", len(conversation_results))
            except Exception as e:
                logger.warning("Conversation-specific search failed: %s", e)
        
        # Then search all documents with normal threshold
        logger.info("🔍 Searching all documents")
        all_results = await self.embedding_service.search_similar_documents(
            query=query,
            top_k=top_k * 2,  # Get more results to have options
            threshold=self.similarity_threshold,
            filter_metadata=None
        )
        logger.info("Found %d general results", len(all_results))
        
        # Combine results, prioritizing conversation-specific ones
        combined_results = []
        seen_content = set()
        
        # Add conversation-specific results first
        for doc in conversation_results:
            content = doc.get("content", "")[:100]  # Use first 100 chars as key
            if content not in seen_content:
                doc["priority"] = "conversation"
                combined_results.append(doc)
                seen_content.add(content)
        
        # Add general results
        for doc in all_results:
            content = doc.get("content", "")[:100]
            if content not in seen_content and len(combined_results) < top_k:
                doc["priority"] = "general"
                combined_results.append(doc)
                seen_content.add(content)
        
        # Filter by adaptive threshold
        adaptive_threshold = self.similarity_threshold
        if conversation_results:
            # Lower threshold if we have conversation-specific results
            adaptive_threshold = min(self.similarity_threshold, 0.1)
            logger.info("Using adaptive threshold: %f (conversation context)", adaptive_threshold)
        
        relevant_docs = []
        for i, r in enumerate(combined_results):
            score = r.get("similarity_score", 0)
            if score >= adaptive_threshold:
                relevant_docs.append({
                    "content": r.get("content", ""),
                    "similarity_score": score,
                    "priority": r.get("priority", "general"),
                    "metadata": {
                        "document_id": r.get("document_id"),
                        "source_file": r.get("source_file", "Unknown"),
                        "chunk_index": r.get("chunk_index", 0),
                        "confidence": score,
                        "priority": r.get("priority", "general")
                    }
                })
        
        logger.info("Retrieved %d relevant documents (threshold: %f)", len(relevant_docs), adaptive_threshold)
        return relevant_docs
        
    except Exception as e:
        logger.exception("❌ Error retrieving relevant documents: %s", e)
        return []

# Also update the generate_response method to pass conversation_id
async def generate_response(
    self,
    query: str,
    user_id: int,
    conversation_id: Optional[int] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None
) -> Dict[str, Any]:
    """
    Updated to use conversation context in document retrieval
    """
    try:
        logger.info("🤖 RAG generating response for user_id=%s, query='%s...'", user_id, (query or "")[:60])
        if not self._model_ready:
            logger.info("🔄 RAG not ready, initializing...")
            await self.initialize()

        processed_query = await self._preprocess_query(query)
        
        # Pass conversation_id to retrieval method
        relevant_docs = await self._retrieve_relevant_documents(
            processed_query, 
            top_k=self.top_k_documents,
            conversation_id=conversation_id
        )
        
        context = await self._build_context(relevant_docs, processed_query)

        if conversation_history is None:
            conversation_history = []

        final_prompt = await self._build_final_prompt(processed_query, context, conversation_history)
        try:
            generated_response = await self._generate_with_llm(final_prompt)
            fallback_used = False
        except Exception as e:
            logger.warning("LLM generation failed, using fallback. Error: %s", e)
            generated_response = await self._generate_fallback_response(query)
            fallback_used = True

        response_data = {
            "response": generated_response,
            "sources": [doc.get("metadata") for doc in relevant_docs],
            "confidence": await self._calculate_confidence(relevant_docs),
            "timestamp": datetime.utcnow().isoformat(),
            "context_used": len(relevant_docs) > 0,
            "model_used": self.model_name,
            "provider": self.llm_provider,
            "fallback_used": fallback_used,
            "debug_info": {
                "processed_query": processed_query,
                "num_relevant_docs": len(relevant_docs),
                "context_length": len(context),
                "prompt_length": len(final_prompt),
                "conversation_id": conversation_id,
                "priority_breakdown": {
                    "conversation": len([d for d in relevant_docs if d.get("priority") == "conversation"]),
                    "general": len([d for d in relevant_docs if d.get("priority") == "general"])
                }
            }
        }
        return response_data

    except Exception as e:
        logger.exception("❌ Error in RAG generate_response: %s", e)
        fallback_response = await self._generate_fallback_response(query)
        return {
            "response": fallback_response,
            "sources": [],
            "confidence": 0.0,
            "timestamp": datetime.utcnow().isoformat(),
            "context_used": False,
            "error": str(e),
            "fallback_used": True,
            "model_used": getattr(self, "model_name", "unknown"),
            "provider": getattr(self, "llm_provider", "unknown"),
        }

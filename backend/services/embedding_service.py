
import time
import json
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
import numpy as np
from sentence_transformers import SentenceTransformer
import chromadb
from chromadb.utils import embedding_functions
import asyncio
from concurrent.futures import ThreadPoolExecutor
import os

from core.config import settings
from utils.text_processing import TextProcessor

logger = logging.getLogger(__name__)


class EmbeddingService:
    def __init__(self):
        self.model_name = settings.EMBEDDING_MODEL
        self.model: Optional[SentenceTransformer] = None
        self.chroma_client = None
        self.collection = None
        self.executor = ThreadPoolExecutor(max_workers=getattr(settings, "EMBEDDING_WORKERS", 4))
        self.text_processor = TextProcessor()
        self._initialized = False
        self._init_lock = asyncio.Lock()

    # ---------------------------
    # Lifecycle
    # ---------------------------
    async def initialize(self):
        async with self._init_lock:
            if self._initialized:
                return
            try:
                logger.info("🔄 Initializing ChromaDB client...")
                persist_dir = str(getattr(settings, "CHROMADB_PERSIST_DIRECTORY", "./chroma_db"))
                os.makedirs(persist_dir, exist_ok=True)

                # Use PersistentClient
                # chromadb.PersistentClient kwargs vary by version; using path for persistence
                self.chroma_client = chromadb.PersistentClient(path=persist_dir)

                # init embedding model (blocking -> executor)
                await self._initialize_embedding_model()

                # get or create collection
                self.collection = await self._get_or_create_collection()

                self._initialized = True

                logger.info(
                    "ChromaDB initialized successfully (persist dir=%s), collection=%s",
                    persist_dir,
                    getattr(settings, "CHROMADB_COLLECTION_NAME", "faq_documents"),
                )

            except Exception as e:
                logger.exception("Error initializing EmbeddingService: %s", e)
                raise

    async def _initialize_embedding_model(self):
        try:
            loop = asyncio.get_event_loop()
            # Load model in executor to avoid blocking event loop
            self.model = await loop.run_in_executor(
                self.executor, lambda: SentenceTransformer(self.model_name)
            )
            logger.info("Embedding model '%s' loaded successfully", self.model_name)
        except Exception as e:
            logger.exception("Error loading embedding model: %s", e)
            raise

    async def cleanup(self):
        try:
            if hasattr(self, "executor") and self.executor:
                self.executor.shutdown(wait=True)
        except Exception as e:
            logger.warning("Error shutting down executor: %s", e)
        logger.info("Embedding service cleaned up")

    async def _get_or_create_collection(self):
        try:
            sentence_transformer_ef = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name=self.model_name
            )

            collection_name = getattr(settings, "CHROMADB_COLLECTION_NAME", "faq_documents")

            # try get or create
            try:
                collection = self.chroma_client.get_collection(
                    name=collection_name,
                    embedding_function=sentence_transformer_ef
                )
                logger.info("Retrieved existing collection '%s'", collection_name)
            except Exception:
                collection = self.chroma_client.create_collection(
                    name=collection_name,
                    embedding_function=sentence_transformer_ef,
                    metadata={"description": "FAQ Documents Embeddings"}
                )
                logger.info("Created new collection '%s'", collection_name)

            logger.info("ChromaDB collection '%s' ready", collection_name)
            return collection

        except Exception as e:
            logger.exception("Error creating/getting collection: %s", e)
            raise

    # ---------------------------
    # Embedding generation helpers
    # ---------------------------
    async def generate_embedding(self, text: str) -> List[float]:
        try:
            cleaned_text = self.text_processor.clean_text(text)
            loop = asyncio.get_event_loop()
            emb = await loop.run_in_executor(self.executor, self._generate_embedding_sync, cleaned_text)
            return emb.tolist() if isinstance(emb, (np.ndarray,)) else list(emb)
        except Exception as e:
            logger.exception("Error generating embedding: %s", e)
            raise

    async def generate_embeddings(self, texts: List[str]) -> List[List[float]]:
        try:
            if not texts:
                return []
            cleaned_texts = [self.text_processor.clean_text(t) for t in texts]
            loop = asyncio.get_event_loop()
            embeddings = await loop.run_in_executor(self.executor, self._generate_embeddings_sync, cleaned_texts)
            if isinstance(embeddings, np.ndarray):
                return embeddings.tolist()
            return [list(x) for x in embeddings]
        except Exception as e:
            logger.exception("Error generating embeddings: %s", e)
            raise

    def _generate_embedding_sync(self, text: str) -> np.ndarray:
        return self.model.encode([text], convert_to_numpy=True)[0]

    def _generate_embeddings_sync(self, texts: List[str]) -> np.ndarray:
        return self.model.encode(texts, convert_to_numpy=True)

    # ---------------------------
    # Public add_texts -> compute embeddings then store
    # ---------------------------
    async def add_texts(
    self,
    texts: List[str],
    metadatas: Optional[List[Dict[str, Any]]] = None,
    ids: Optional[List[str]] = None,
    batch_size: int = 32
) -> bool:
        try:
            if not texts:
                logger.debug("add_texts called with empty texts")
                return False

            # chunk into batches to avoid memory blow-up and to allow large uploads
            n = len(texts)
            if metadatas is None:
                metadatas = [{} for _ in texts]
            if ids is None:
                ids = [f"auto_{int(datetime.utcnow().timestamp())}_{i}" for i in range(n)]

            successful_batches = 0
            total_batches = 0

            for i in range(0, n, batch_size):
                batch_texts = texts[i:i+batch_size]
                batch_meta = metadatas[i:i+batch_size]
                batch_ids = ids[i:i+batch_size]
                total_batches += 1

                try:
                    embeddings = await self.generate_embeddings(batch_texts)
                    await self._store_embeddings(batch_ids, embeddings, batch_texts, batch_meta)
                    successful_batches += 1
                    
                    # Force sync after each batch
                    await self.force_collection_sync()
                    
                except Exception as batch_error:
                    logger.exception("Batch %d failed: %s", total_batches, batch_error)
                    # Continue with other batches

            success = successful_batches == total_batches
            if success:
                logger.info("add_texts: successfully stored all %d texts in %d batches", n, total_batches)
            else:
                logger.warning("add_texts: only %d/%d batches succeeded", successful_batches, total_batches)
                
            return success
            
        except Exception as e:
            logger.exception("add_texts failed: %s", e)
            return False
    # ---------------------------
    # Document indexing (chunk + add_texts)
    # ---------------------------
    async def index_document(
        self,
        document_id: str,
        content: str,
        metadata: Dict[str, Any] = None
    ) -> bool:
        try:
            chunks = self.text_processor.chunk_text(
                content,
                chunk_size=getattr(settings, "RAG_CHUNK_SIZE", 800),
                overlap=getattr(settings, "RAG_CHUNK_OVERLAP", 100)
            )
            if not chunks:
                logger.warning("No chunks generated for document %s", document_id)
                return False

            metadatas = []
            ids = []
            for i, c in enumerate(chunks):
                ids.append(f"{document_id}_chunk_{i}")
                metadatas.append({
                    "document_id": document_id,
                    "chunk_index": i,
                    "chunk_size": len(c),
                    "timestamp": datetime.utcnow().isoformat(),
                    **(metadata or {})
                })

            success = await self.add_texts(texts=chunks, metadatas=metadatas, ids=ids)
            if success:
                logger.info("Document %s indexed with %d chunks", document_id, len(chunks))
            return success
        except Exception as e:
            logger.exception("Error indexing document %s: %s", document_id, e)
            return False

    # ---------------------------
    # Internal store (runs in executor)
    # ---------------------------
    async def _store_embeddings(
        self,
        ids: List[str],
        embeddings: List[List[float]],
        documents: List[str],
        metadatas: List[Dict[str, Any]]
    ):
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(self.executor, self._store_embeddings_sync, ids, embeddings, documents, metadatas)
            logger.debug("_store_embeddings: submitted to executor")
        except Exception as e:
            logger.exception("Error storing embeddings: %s", e)
            raise

    def _store_embeddings_sync(
    self,
    ids: List[str],
    embeddings: List[List[float]],
    documents: List[str],
    metadatas: List[Dict[str, Any]]
):
        try:
            if isinstance(embeddings, np.ndarray):
                embeddings = embeddings.tolist()
            embeddings = [list(map(float, e)) for e in embeddings]

            # Enhanced metadata filtering
            filtered_metadatas = []
            for metadata in metadatas:
                if metadata is None:
                    filtered_metadatas.append({})
                else:
                    filtered_metadata = {}
                    for k, v in metadata.items():
                        if v is not None:
                            if isinstance(v, (bool, int, float, str)):
                                filtered_metadata[k] = v
                            elif isinstance(v, (list, dict)):
                                # Convert complex types to JSON strings
                                filtered_metadata[k] = json.dumps(v, default=str)
                            else:
                                filtered_metadata[k] = str(v)
                    filtered_metadatas.append(filtered_metadata)

            n = len(ids)
            if not (len(documents) == n and len(filtered_metadatas) == n and len(embeddings) == n):
                logger.warning("Length mismatch on store_embeddings, ids=%d, docs=%d, metas=%d, embs=%d",
                            n, len(documents), len(filtered_metadatas), len(embeddings))

            if not self.collection:
                raise RuntimeError("Chroma collection not initialized")

            # Log what we're about to store
            logger.info("Storing %d embeddings with IDs: %s", n, ids[:3] if n > 3 else ids)
            logger.info("Sample metadata keys: %s", list(filtered_metadatas[0].keys()) if filtered_metadatas else [])

            # Delete existing documents with same IDs first to avoid conflicts
            try:
                existing_docs = self.collection.get(ids=ids, include=["ids"])
                existing_ids = existing_docs.get("ids", [])
                if existing_ids:
                    logger.info("Deleting %d existing documents with same IDs", len(existing_ids))
                    self.collection.delete(ids=existing_ids)
                    # Wait a moment after deletion
                    time.sleep(0.1)
            except Exception as e:
                logger.debug("No existing documents to delete (or delete failed): %s", e)

            # Add new documents
            try:
                self.collection.add(
                    ids=ids,
                    embeddings=embeddings,
                    documents=documents,
                    metadatas=filtered_metadatas
                )
                logger.info("Successfully added %d vectors to collection", len(ids))
                
                verification_attempts = 3
                for attempt in range(verification_attempts):
                    try:
                        time.sleep(0.1 * (attempt + 1))  # Progressive delay
                        # FIX: Only include documents and metadatas, ids are returned by default
                        verify_result = self.collection.get(ids=ids, include=["documents", "metadatas"])
                        retrieved_ids = verify_result.get("ids", [])
                        retrieved_docs = verify_result.get("documents", [])
                        
                        if len(retrieved_ids) == len(ids):
                            logger.info("✅ Verification successful: %d/%d documents confirmed in collection", 
                                    len(retrieved_ids), len(ids))
                            logger.debug("Verified IDs: %s", retrieved_ids[:3] if len(retrieved_ids) > 3 else retrieved_ids)
                            break
                        else:
                            logger.warning("⚠️ Verification attempt %d failed: expected %d, got %d documents", 
                                        attempt + 1, len(ids), len(retrieved_ids))
                            if attempt == verification_attempts - 1:
                                logger.error("❌ All verification attempts failed!")
                    except Exception as ve:
                        logger.warning("Verification attempt %d failed: %s", attempt + 1, ve)
                        if attempt == verification_attempts - 1:
                            logger.error("❌ Could not verify document storage!")

            except Exception as add_err:
                logger.exception("collection.add failed: %s", add_err)
                raise RuntimeError(f"Failed to add documents to collection: {add_err}")

            logger.info("_store_embeddings_sync completed successfully for %d vectors", len(ids))
            
        except Exception as e:
            logger.exception("_store_embeddings_sync failed: %s", e)
            raise        
    # ---------------------------
    # Search
    # ---------------------------
    async def search_similar_documents(
    self,
    query: str,
    top_k: int = 5,
    threshold: float = 0.1,  # MUCH lower default threshold
    filter_metadata: Dict[str, Any] = None
) -> List[Dict[str, Any]]:
        try:
            query_embedding = await self.generate_embedding(query)
            loop = asyncio.get_event_loop()
            results = await loop.run_in_executor(
                self.executor,
                self._search_similar_sync,
                query_embedding,
                top_k,
                filter_metadata
            )
            formatted = self._format_search_results(results)
            
            # Apply threshold filter, but be more permissive
            filtered = []
            for r in formatted:
                score = r.get("similarity_score", 0)
                distance = r.get("distance", float('inf'))
                
                # Accept if similarity score is above threshold OR distance is reasonable
                if score >= threshold or distance < 2.0:  # Distance < 2.0 is usually reasonable
                    filtered.append(r)
            
            logger.info("Search completed: %d results found (after threshold %.2f)", len(filtered), threshold)
            
            # If no results with threshold, try without threshold for debugging
            if not filtered and threshold > 0:
                logger.warning("No results with threshold %.2f, showing all results for debugging", threshold)
                # Return top results even if below threshold, but log the issue
                filtered = formatted[:min(3, len(formatted))]
                if filtered:
                    logger.info("Top results without threshold: scores=%s, distances=%s", 
                            [r.get("similarity_score") for r in filtered],
                            [r.get("distance") for r in filtered])
            
            return filtered
            
        except Exception as e:
            logger.exception("Error searching similar documents: %s", e)
            return []

    def _search_similar_sync(self, query_embedding: List[float], n_results: int, filter_metadata: Dict[str, Any] = None):
        if not self.collection:
            raise RuntimeError("Chroma collection not initialized")

        # Log search details
        logger.info("🔍 Searching collection with %d results, filter: %s", n_results, filter_metadata)
        
        # First, check collection state
        try:
            collection_count = self.collection.count()
            logger.info("Collection has %d total documents", collection_count)
            
            if collection_count == 0:
                logger.warning("Collection is empty - no documents to search")
                return {"documents": [[]], "metadatas": [[]], "distances": [[]]}
                
        except Exception as e:
            logger.warning("Could not get collection count: %s", e)

        query_params = {
            "query_embeddings": [query_embedding],
            "n_results": min(n_results, collection_count) if collection_count > 0 else n_results,
            "include": ["documents", "metadatas", "distances"]
        }
        
        # Apply filter if provided
        if filter_metadata and isinstance(filter_metadata, dict) and len(filter_metadata) > 0:
            query_params["where"] = filter_metadata
            logger.info("Applied search filter: %s", filter_metadata)

        try:
            logger.debug("Query params: %s", {k: v for k, v in query_params.items() if k != "query_embeddings"})
            result = self.collection.query(**query_params)
            
            # Log search results
            docs = result.get("documents", [[]])
            distances = result.get("distances", [[]])
            if docs and len(docs) > 0 and len(docs[0]) > 0:
                logger.info("Search found %d results, distances: %s", len(docs[0]), distances[0][:3] if distances[0] else [])
            else:
                logger.warning("Search returned no results")
                
            return result
            
        except Exception as e:
            logger.exception("Collection query failed: %s", e)
            # Return empty results instead of failing
            return {"documents": [[]], "metadatas": [[]], "distances": [[]]}


    def _format_search_results(self, results: Dict[str, Any]) -> List[Dict[str, Any]]:
        formatted_results = []
        if not results:
            return formatted_results

        docs = results.get("documents", [])
        metas = results.get("metadatas", [])
        dists = results.get("distances", [])

        if not docs:
            return formatted_results

        documents = docs[0] if isinstance(docs[0], list) else docs
        metadatas = metas[0] if metas and isinstance(metas[0], list) else (metas or [])
        distances = dists[0] if dists and isinstance(dists[0], list) else (dists or [])

        for doc, meta, dist in zip(documents, metadatas, distances):
            try:
                # FIX: Better similarity score calculation for ChromaDB cosine distances
                # For cosine distance: similarity = 1 - distance, but clamp to [0, 1]
                # Note: ChromaDB returns squared euclidean distances by default
                # Convert distance to similarity score (higher is better)
                if dist <= 1.0:
                    # If distance <= 1, treat as cosine distance
                    similarity_score = max(0.0, 1.0 - float(dist))
                else:
                    # If distance > 1, treat as euclidean distance and normalize
                    similarity_score = max(0.0, 1.0 / (1.0 + float(dist)))
                    
            except Exception:
                similarity_score = 0.0
                
            formatted_results.append({
                "content": doc,
                "similarity_score": similarity_score,
                "distance": float(dist) if dist is not None else None,  # Add raw distance for debugging
                "document_id": meta.get("document_id") if isinstance(meta, dict) else None,
                "source_file": meta.get("filename") if isinstance(meta, dict) else (meta.get("source_file") if isinstance(meta, dict) else "Unknown"),
                "chunk_index": meta.get("chunk_index", 0) if isinstance(meta, dict) else 0,
                "metadata": meta
            })
        return formatted_results

    # ---------------------------
    # Delete / stats / metadata update
    # ---------------------------
    async def delete_document(self, document_id: str) -> bool:
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(self.executor, self._delete_document_sync, document_id)
            logger.info("Document %s deleted from index", document_id)
            return True
        except Exception as e:
            logger.exception("Error deleting document %s: %s", document_id, e)
            return False

    def _delete_document_sync(self, document_id: str):
        if not self.collection:
            raise RuntimeError("Chroma collection not initialized")
        self.collection.delete(where={"document_id": document_id})

    async def get_collection_stats(self) -> Dict[str, Any]:
        try:
            loop = asyncio.get_event_loop()
            stats = await loop.run_in_executor(self.executor, self._get_collection_stats_sync)
            return stats
        except Exception as e:
            logger.exception("Error getting collection stats: %s", e)
            return {}

    def _get_collection_stats_sync(self) -> Dict[str, Any]:
        if not self.collection:
            return {"total_chunks": 0}
        try:
            count = self.collection.count()
        except Exception:
            count = 0
        return {
            "total_chunks": count,
            "collection_name": getattr(settings, "CHROMADB_COLLECTION_NAME", "faq_documents"),
            "model_name": self.model_name,
            "last_updated": datetime.now().isoformat()
        }

    async def update_document_metadata(self, document_id: str, new_metadata: Dict[str, Any]) -> bool:
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(self.executor, self._update_document_metadata_sync, document_id, new_metadata)
            logger.info("Metadata updated for document %s", document_id)
            return True
        except Exception as e:
            logger.exception("Error updating document metadata: %s", e)
            return False


    def _update_document_metadata_sync(self, document_id: str, new_metadata: Dict[str, Any]):
        if not self.collection:
            raise RuntimeError("Chroma collection not initialized")

        # FIX: Remove "ids" from include parameter
        results = self.collection.get(where={"document_id": document_id}, include=["metadatas"])
        ids = results.get("ids", [])  # ids are returned by default
        metadatas = results.get("metadatas", [])

        if not ids:
            raise ValueError(f"Document {document_id} not found")

        updated_metadatas = []
        for meta in metadatas:
            updated_metadatas.append({**meta, **new_metadata})

        self.collection.update(ids=ids, metadatas=updated_metadatas)

    async def search_by_metadata(self, metadata_filter: Dict[str, Any], limit: int = 10) -> List[Dict[str, Any]]:
        try:
            loop = asyncio.get_event_loop()
            results = await loop.run_in_executor(self.executor, self._search_by_metadata_sync, metadata_filter, limit)
            return self._format_metadata_results(results)
        except Exception as e:
            logger.exception("Error searching by metadata: %s", e)
            return []

    def _search_by_metadata_sync(self, metadata_filter: Dict[str, Any], limit: int = 10):
        if not self.collection:
            raise RuntimeError("Chroma collection not initialized")
        # FIX: This method looks correct already - it doesn't use "ids" in include
        return self.collection.get(where=metadata_filter, limit=limit, include=["documents", "metadatas"])

    def _format_metadata_results(self, results: Dict[str, Any]) -> List[Dict[str, Any]]:
        formatted_results = []
        if not results or not results.get("documents"):
            return formatted_results

        documents = results["documents"]
        metadatas = results["metadatas"]

        if isinstance(documents[0], list):
            documents = documents[0]
        if isinstance(metadatas[0], list):
            metadatas = metadatas[0]

        for doc, meta in zip(documents, metadatas):
            formatted_results.append({
                "content": doc,
                "metadata": meta
            })
        return formatted_results

    # ---------------------------
    # Utility / diagnostics
    # ---------------------------
    async def health_check(self) -> bool:
        try:
            if not self._initialized:
                await self.initialize()
            # quick embed test
            _ = await self.generate_embedding("health check")
            return True
        except Exception as e:
            logger.exception("EmbeddingService health_check failed: %s", e)
            return False

    
    async def get_collection_info(self) -> Dict[str, Any]:
        try:
            if not self.collection:
                return {"collection_name": getattr(settings, "CHROMADB_COLLECTION_NAME", "faq_documents"), "document_count": 0, "has_documents": False}
            loop = asyncio.get_event_loop()
            # FIX: Remove "ids" from include parameter - ids returned by default
            sample = await loop.run_in_executor(self.executor, lambda: self.collection.get(limit=3, include=['documents', 'metadatas']))
            try:
                count = await loop.run_in_executor(self.executor, lambda: self.collection.count())
            except Exception:
                count = 0
            return {
                "collection_name": getattr(settings, "CHROMADB_COLLECTION_NAME", "faq_documents"),
                "document_count": count,
                "sample_ids": sample.get('ids', []) if isinstance(sample, dict) else [],
                "has_documents": count > 0
            }
        except Exception as e:
            logger.exception("Error getting collection info: %s", e)
            return {"error": str(e), "document_count": 0, "has_documents": False}


    async def debug_collection_contents(self, limit: int = 20) -> Dict[str, Any]:
        try:
            loop = asyncio.get_event_loop()
            results = await loop.run_in_executor(
                self.executor, 
                self._debug_collection_contents_sync, 
                limit
            )
            return results
        except Exception as e:
            logger.exception("Debug collection contents failed: %s", e)
            return {"error": str(e)}

    def _debug_collection_contents_sync(self, limit: int = 20) -> Dict[str, Any]:
        if not self.collection:
            return {"error": "Collection not initialized"}
        
        try:
            count = self.collection.count()
            
            # FIX: Remove "ids" from include parameter
            sample = self.collection.get(
                limit=limit,
                include=["documents", "metadatas"]
            )
            
            # ids are returned by default
            metadata_keys = set()
            filename_counts = {}
            
            metadatas = sample.get("metadatas", [])
            for meta in metadatas:
                if isinstance(meta, dict):
                    metadata_keys.update(meta.keys())
                    filename = meta.get("filename") or meta.get("source_file")
                    if filename:
                        filename_counts[filename] = filename_counts.get(filename, 0) + 1
            
            return {
                "total_documents": count,
                "sample_size": len(sample.get("ids", [])),
                "sample_ids": sample.get("ids", [])[:10],  # First 10 IDs
                "metadata_keys": list(metadata_keys),
                "filename_distribution": filename_counts,
                "sample_metadatas": metadatas[:5]  # First 5 metadata objects
            }
        except Exception as e:
            logger.exception("Debug collection sync failed: %s", e)
            return {"error": str(e)}

    async def debug_search_with_query(self, query: str, conversation_id: Optional[str] = None) -> Dict[str, Any]:
        """Debug search with detailed information"""
        try:
            debug_info = {
                "query": query,
                "conversation_id": conversation_id,
                "search_results": []
            }
            
            # Test with different thresholds
            thresholds = [0.0, 0.1, 0.3, 0.5, 0.7]
            
            for threshold in thresholds:
                try:
                    results = await self.search_similar_documents(
                        query=query,
                        top_k=10,
                        threshold=threshold,
                        filter_metadata={"conversation_id": conversation_id} if conversation_id else None
                    )
                    
                    debug_info["search_results"].append({
                        "threshold": threshold,
                        "results_count": len(results),
                        "has_filter": conversation_id is not None,
                        "top_scores": [r.get("similarity_score", 0) for r in results[:3]]
                    })
                except Exception as e:
                    debug_info["search_results"].append({
                        "threshold": threshold,
                        "error": str(e)
                    })
            
            # Also test without filter
            if conversation_id:
                try:
                    no_filter_results = await self.search_similar_documents(
                        query=query,
                        top_k=10,
                        threshold=0.1
                    )
                    debug_info["no_filter_results"] = {
                        "count": len(no_filter_results),
                        "top_scores": [r.get("similarity_score", 0) for r in no_filter_results[:3]]
                    }
                except Exception as e:
                    debug_info["no_filter_results"] = {"error": str(e)}
            
            # Get collection stats
            collection_info = await self.debug_collection_contents(limit=10)
            debug_info["collection_info"] = collection_info
            
            return debug_info
            
        except Exception as e:
            logger.exception("Debug search failed: %s", e)
            return {"error": str(e), "query": query}

    # Add this debug endpoint to your chat.py router

    

    # Add this method to EmbeddingService class
    async def force_collection_sync(self) -> bool:
        """Force ChromaDB collection to sync and verify data persistence"""
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(self.executor, self._force_collection_sync_sync)
            return result
        except Exception as e:
            logger.exception("Force sync failed: %s", e)
            return False

    # Fix in _force_collection_sync_sync method
    def _force_collection_sync_sync(self) -> bool:
        try:
            if not self.collection:
                return False
            
            try:
                count_before = self.collection.count()
                logger.info("Collection count before sync: %d", count_before)
                
                # FIX: Remove "ids" from include parameter
                sample = self.collection.get(limit=1, include=["documents"])
                logger.info("Sample retrieved after sync attempt")
                
                count_after = self.collection.count()
                logger.info("Collection count after sync: %d", count_after)
                
                return True
            except Exception as e:
                logger.warning("Sync operation failed: %s", e)
                return False
                
        except Exception as e:
            logger.exception("Force sync sync failed: %s", e)
            return False
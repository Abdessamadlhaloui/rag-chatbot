// src/contexts/ChatProvider.tsx
import React, {
  createContext,
  useContext,
  useState,
  useCallback,
  ReactNode,
  useEffect,
  useMemo,
} from "react";

export interface Message {
  id: string;
  type: "user" | "bot" | "system";
  content: string;
  file?: File;
  timestamp: string;
  isGenerating?: boolean;
}

export interface Conversation {
  id: string;
  title: string;
  lastMessage: string;
  messages: Message[];
  createdAt: string;
  updatedAt: string;
}

interface ChatContextType {
  messages: Message[];
  isTyping: boolean;
  conversations: Conversation[];
  currentChatId: string | null;
  sendMessage: (content: string, file?: File | null) => Promise<void>;
  newChat: () => void;
  deleteChat: (chatId: string) => void;
  setCurrentChatId: (chatId: string) => void;
  clearChat: () => void;
  apiStatus: { status: "ok" | "error" | "checking"; message: string };
}

const ChatContext = createContext<ChatContextType | undefined>(undefined);

interface ChatProviderProps {
  children: ReactNode;
}

/* ---------- Mock responses de test ---------- */
const mockResponses = [
  "Voici une réponse de test générée automatiquement. Le système fonctionne correctement !",
  "C'est une excellente question ! Voici ma réponse simulée pour vos tests.",
  "Je comprends votre demande. Cette réponse est générée localement pour les tests.",
  "Merci pour votre message ! Voici une réponse automatique de développement.",
  "Le système de chat fonctionne parfaitement. Cette réponse est créée pour tester l'interface.",
  "Excellente question ! Je suis une IA de test qui génère des réponses aléatoirement.",
  "Votre message a été bien reçu. Voici une réponse de démonstration.",
  "C'est un plaisir de vous répondre ! Cette réponse est générée pour les tests.",
  "Je suis là pour vous aider ! Cette réponse temporaire valide le bon fonctionnement du chat.",
  "Parfait ! Le système de messagerie fonctionne comme prévu avec cette réponse de test."
];

const generateMockResponse = async (userMessage: string): Promise<string> => {
  const delay = Math.random() * 2000 + 1000;
  await new Promise((resolve) => setTimeout(resolve, delay));

  const lowerMessage = userMessage.toLowerCase();

  if (lowerMessage.includes("bonjour") || lowerMessage.includes("salut") || lowerMessage.includes("hello")) {
    return "Bonjour ! Je suis ravi de vous rencontrer. Comment puis-je vous aider aujourd'hui ?";
  }
  if (lowerMessage.includes("comment") && lowerMessage.includes("ça va")) {
    return "Je vais très bien, merci ! Et vous ? Comment se passe votre journée ?";
  }
  if (lowerMessage.includes("test") || lowerMessage.includes("teste")) {
    return "Parfait ! Le système de test fonctionne correctement. Tous les composants sont opérationnels.";
  }
  if (lowerMessage.includes("aide") || lowerMessage.includes("help")) {
    return "Je suis là pour vous aider ! Posez-moi n'importe quelle question et je ferai de mon mieux pour vous répondre.";
  }
  if (lowerMessage.includes("merci") || lowerMessage.includes("thanks")) {
    return "Je vous en prie ! C'est un plaisir de pouvoir vous aider.";
  }
  if (lowerMessage.includes("code") || lowerMessage.includes("programmation")) {
    return "Je peux vous aider avec la programmation ! Quel langage ou quelle technologie vous intéresse ?";
  }
  if (lowerMessage.includes("design") || lowerMessage.includes("interface")) {
    return "Le design d'interface est passionnant ! Cette interface utilise React, Tailwind CSS et Framer Motion pour une expérience moderne.";
  }

  const randomIndex = Math.floor(Math.random() * mockResponses.length);
  return mockResponses[randomIndex];
};

/* ---------- Configuration API ---------- */
const API_BASE = (import.meta as any).env?.VITE_API_URL || `${window.location.origin}/api/v1`;
const TOKEN_STORAGE_KEY = "auth_token";

const getAuthHeaders = (token?: string, isFormData = false): HeadersInit => {
  const headers: HeadersInit = {};
  if (!isFormData) {
    headers["Accept"] = "application/json";
    headers["Content-Type"] = "application/json";
  }
  const t = token || (typeof window !== "undefined" ? localStorage.getItem(TOKEN_STORAGE_KEY) : null);
  if (t) headers["Authorization"] = `Bearer ${t}`;
  return headers;
};

const makeId = (prefix = "") => `${prefix}${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 9)}`;

/* --------------- STREAM / SSE PARSER (robust) ----------------
   - Lit resp.body en stream (si présent), traite les lignes
   - Capture:
       * payload JSON sous "data: {...}"
       * lignes non préfixées (plain text) — utile si serveur envoie texte brut
       * accumulation de fragments (delta/content/reply)
   - Retour: { obj: lastUsefulJSON|null, text: accumulatedText|null, rawTail: trailingRawText|null }
*/
const parseSSEStreamForResponse = async (resp: Response, onPartial?: (obj: any) => void): Promise<{ obj: any | null; text: string | null; rawTail: string | null }> => {
  if (!resp.body) return { obj: null, text: null, rawTail: null };
  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buf = "";
  let finalObj: any | null = null;
  let accumulatedText = "";
  let rawTail = "";

  // helper to process a line (could be "data: ..." or plain)
  const processLine = (line: string) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    if (trimmed.startsWith("data:")) {
      const payload = trimmed.slice(5).trim();
      try {
        const obj = JSON.parse(payload);
        if (onPartial) onPartial(obj);

        // accumulate textual pieces
        if (typeof obj === "string") accumulatedText += obj;
        else {
          if (obj?.content && typeof obj.content === "string") accumulatedText += obj.content;
          if (obj?.text && typeof obj.text === "string") accumulatedText += obj.text;
          if (obj?.delta && typeof obj.delta === "string") accumulatedText += obj.delta;
          if (obj?.reply && typeof obj.reply === "string") accumulatedText += obj.reply;
          if (obj?.messages && Array.isArray(obj.messages)) {
            for (const m of obj.messages) {
              if (m?.content) accumulatedText += m.content;
            }
          }
        }

        // heuristics: if JSON contains a reply/message/messages/answer, treat as useful final JSON candidate
        if (obj?.reply || obj?.message || obj?.messages || obj?.answer || obj?.output) {
          finalObj = obj;
        }
        if (obj?.done === true && obj.file_processed && !finalObj) {
          finalObj = obj;
        }
      } catch (e) {
        // not JSON in payload; append raw
        rawTail += payload + "\n";
      }
    } else {
      // plain line (not prefixed) — accumulate as possible assistant text
      rawTail += line + "\n";
      accumulatedText += line + "\n";
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });

      // process by lines — handles chunk boundaries
      let idx;
      while ((idx = buf.indexOf("\n")) !== -1) {
        const line = buf.slice(0, idx);
        buf = buf.slice(idx + 1);
        processLine(line);
      }

      // occasionally process double-newline blocks (SSE event boundaries)
      // If buffer contains a complete event block separated by blank line, split and process it
      if (buf.includes("\n\n") || buf.includes("\r\n\r\n")) {
        const parts = buf.split(/\r?\n\r?\n/);
        for (let i = 0; i < parts.length - 1; i++) {
          const block = parts[i];
          const lines = block.split(/\r?\n/);
          for (const l of lines) processLine(l);
        }
        buf = parts[parts.length - 1];
      }
    }

    // leftover buffer: may contain last line without newline
    if (buf && buf.trim()) {
      // try to parse trailing 'data: {...}' or treat as raw text
      const match = buf.match(/data:\s*(\{[\s\S]*\})/);
      if (match) {
        try {
          const obj = JSON.parse(match[1]);
          if (!finalObj) finalObj = obj;
        } catch (e) {
          rawTail += buf;
        }
      } else {
        rawTail += buf;
        accumulatedText += buf;
      }
    }
  } catch (err) {
    console.warn("parseSSEStreamForResponse error:", err);
  }

  return { obj: finalObj, text: accumulatedText ? accumulatedText.trim() : null, rawTail: rawTail ? rawTail.trim() : null };
};

/* ------------------ ChatProvider (main) ------------------ */
export const ChatProvider: React.FC<ChatProviderProps> = ({ children }) => {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [currentChatId, setCurrentChatIdState] = useState<string | null>(null);
  const [isTyping, setIsTyping] = useState(false);
  const [apiStatus, setApiStatus] = useState<{ status: "ok" | "error" | "checking"; message: string }>({
    status: "checking",
    message: "Vérification de l'API..."
  });

  const currentConversation = conversations.find((c) => c.id === currentChatId);
  const messages = currentConversation?.messages || [];

  const generateChatId = useCallback((): string => makeId("chat-"), []);
  const generateMessageId = useCallback((): string => makeId("msg-"), []);

  const generateTitle = useCallback((firstMessage: string): string => {
    const cleanMessage = firstMessage.trim().replace(/\n/g, " ");
    const words = cleanMessage.split(" ").slice(0, 6);
    return words.join(" ") + (cleanMessage.split(" ").length > 6 ? "..." : "");
  }, []);

  const updateConversation = useCallback((chatId: string, updates: Partial<Conversation>) => {
    setConversations((prev) =>
      prev.map((conv) => (conv.id === chatId ? { ...conv, ...updates, updatedAt: new Date().toISOString() } : conv))
    );
  }, []);

  const newChat = useCallback(() => {
    const chatId = generateChatId();
    const now = new Date().toISOString();
    const newConversation: Conversation = {
      id: chatId,
      title: "Nouvelle conversation",
      lastMessage: "",
      messages: [],
      createdAt: now,
      updatedAt: now,
    };
    setConversations((prev) => [newConversation, ...prev]);
    setCurrentChatIdState(chatId);
  }, [generateChatId]);

  const deleteChat = useCallback((chatId: string) => {
    setConversations((prev) => {
      const filtered = prev.filter((c) => c.id !== chatId);
      if (chatId === currentChatId) {
        const newCurrent = filtered.length > 0 ? filtered[0].id : null;
        setCurrentChatIdState(newCurrent);
      }
      return filtered;
    });
  }, [currentChatId]);

  const setCurrentChatId = useCallback((chatId: string) => {
    setCurrentChatIdState(chatId);
  }, []);

  const clearChat = useCallback(() => {
    if (!currentChatId) return;
    updateConversation(currentChatId, {
      messages: [],
      lastMessage: "",
      title: "Nouvelle conversation",
    });
    setIsTyping(false);
  }, [currentChatId, updateConversation]);

  const fetchWithTimeout = useCallback(async (input: RequestInfo, init: RequestInit, ms = 8000): Promise<Response | null> => {
    const controller = new AbortController();
    const id = setTimeout(() => controller.abort(), ms);
    try {
      const resp = await fetch(input, { ...init, signal: controller.signal });
      return resp;
    } catch (e) {
      console.warn("fetch error:", e);
      return null;
    } finally {
      clearTimeout(id);
    }
  }, []);

  const sendMessage = useCallback(
    async (content: string, file?: File | null) => {
      try {
        if (!content.trim() && !file) {
          console.warn("Message vide ignoré");
          return;
        }

        let targetChatId = currentChatId;

        if (!targetChatId) {
          targetChatId = generateChatId();
          const now = new Date().toISOString();
          const newConversation: Conversation = {
            id: targetChatId,
            title: generateTitle(content),
            lastMessage: content.slice(0, 50),
            messages: [],
            createdAt: now,
            updatedAt: now,
          };
          setConversations((prev) => [newConversation, ...prev]);
          setCurrentChatIdState(targetChatId);
        }

        const userMessage: Message = {
          id: generateMessageId(),
          type: "user",
          content,
          file: file || undefined,
          timestamp: new Date().toISOString(),
        };

        const currentConv = conversations.find((c) => c.id === targetChatId);
        const updatedMessages = [...(currentConv?.messages || []), userMessage];

        updateConversation(targetChatId, {
          messages: updatedMessages,
          lastMessage: content.slice(0, 50) + (content.length > 50 ? "..." : ""),
          title: currentConv?.title === "Nouvelle conversation" ? generateTitle(content) : currentConv?.title || generateTitle(content),
        });

        const botMessageId = generateMessageId();
        const tempBotMessage: Message = {
          id: botMessageId,
          type: "bot",
          content: "",
          timestamp: new Date().toISOString(),
          isGenerating: true,
        };

        const messagesWithTemp = [...updatedMessages, tempBotMessage];
        updateConversation(targetChatId, { messages: messagesWithTemp });

        setIsTyping(true);

        const token = typeof window !== "undefined" ? localStorage.getItem(TOKEN_STORAGE_KEY) : null;

        console.log("🔍 DEBUG - API_BASE =", API_BASE);
        console.log("🔍 DEBUG - Sending to backend", { content, chatId: targetChatId, file: file ? file.name : null, tokenPresent: !!token });

        let responseText: string | null = null;

        try {
          if (file) {
            const form = new FormData();
            form.append("message", content);
            form.append("chat_id", targetChatId);
            form.append("file", file, file.name);

            console.log("🔍 DEBUG - FormData entries:");
            for (let [key, value] of form.entries()) {
              console.log(`  ${key}:`, value instanceof File ? `File(${value.name}, ${value.size} bytes)` : value);
            }

            const fileUploadUrl = `${API_BASE}/chat/message/file`;
            const headers = getAuthHeaders(token || undefined, true);
            const resp = await fetchWithTimeout(fileUploadUrl, { method: "POST", headers, body: form }, 20000);

            if (resp) {
              console.log("🔍 DEBUG - Response status:", resp.status);
              // treat as stream if resp.body exists (covers SSE or chunked)
              if (resp.body) {
                const parsed = await parseSSEStreamForResponse(resp, (partial) => {
                  console.log("SSE partial:", partial);
                });
                console.log("🔍 DEBUG - SSE parsed (file):", parsed);
                // Prefer accumulated parsed.text (assembly of fragments)
                if (parsed.text && parsed.text.trim().length > 0) {
                  responseText = parsed.text.trim();
                } else if (parsed.obj) {
                  const data = parsed.obj;
                  if (data?.messages && Array.isArray(data.messages) && data.messages[0]?.content) {
                    responseText = String(data.messages[0].content);
                  } else if (data?.message?.content) {
                    responseText = String(data.message.content);
                  } else if (data?.message) {
                    responseText = String(data.message);
                  } else if (data?.reply) {
                    responseText = String(data.reply);
                  } else if (data?.answer) {
                    responseText = String(data.answer);
                  }
                } else if (parsed.rawTail) {
                  // If rawTail contains a final human-readable line, use it.
                  console.log("🔍 DEBUG - RAW tail:", parsed.rawTail);
                  responseText = parsed.rawTail;
                }
              } else {
                // Non-streaming fallback: try JSON then text
                try {
                  const data = await resp.json();
                  console.log("🔍 DEBUG - Parsed JSON (file):", data);
                  if (data?.messages && Array.isArray(data.messages) && data.messages[0]?.content) {
                    responseText = String(data.messages[0].content);
                  } else if (data?.message?.content) {
                    responseText = String(data.message.content);
                  } else if (data?.message) {
                    responseText = String(data.message);
                  } else if (data?.reply) {
                    responseText = String(data.reply);
                  } else if (data?.answer) {
                    responseText = String(data.answer);
                  } else if (typeof data === "string") {
                    responseText = data;
                  }
                } catch (e) {
                  console.warn("Impossible de parser JSON (file) — fallback to raw text", e);
                  try {
                    const text = await resp.text();
                    console.log("🔍 DEBUG - Raw response (file fallback):", text);
                    if (text && text.trim().length > 0) responseText = text.trim();
                  } catch (te) {
                    console.error("🔍 DEBUG - Could not read response body (file)", te);
                  }
                }
              }
            } else {
              console.error("🔍 DEBUG - No response received for file upload");
            }
          } else {
            const payload = { message: content, chat_id: targetChatId };
            const jsonUrl = `${API_BASE}/chat/message`;
            const headers = getAuthHeaders(token || undefined, false);

            const resp = await fetchWithTimeout(jsonUrl, {
              method: "POST",
              headers,
              body: JSON.stringify(payload),
            }, 15000);

            if (resp) {
              console.log("🔍 DEBUG - Response status:", resp.status);
              if (resp.body) {
                const parsed = await parseSSEStreamForResponse(resp, (partial) => {
                  console.log("SSE partial:", partial);
                });
                console.log("🔍 DEBUG - SSE parsed (json):", parsed);
                if (parsed.text && parsed.text.trim().length > 0) {
                  responseText = parsed.text.trim();
                } else if (parsed.obj) {
                  const data = parsed.obj;
                  if (data?.messages && Array.isArray(data.messages) && data.messages[0]?.content) {
                    responseText = String(data.messages[0].content);
                  } else if (data?.message?.content) {
                    responseText = String(data.message.content);
                  } else if (data?.message) {
                    responseText = String(data.message);
                  } else if (data?.reply) {
                    responseText = String(data.reply);
                  } else if (data?.answer) {
                    responseText = String(data.answer);
                  }
                } else if (parsed.rawTail) {
                  console.log("🔍 DEBUG - RAW tail:", parsed.rawTail);
                  responseText = parsed.rawTail;
                }
              } else {
                try {
                  const data = await resp.json();
                  console.log("🔍 DEBUG - Parsed JSON (json):", data);
                  if (data?.messages && Array.isArray(data.messages) && data.messages[0]?.content) {
                    responseText = String(data.messages[0].content);
                  } else if (Array.isArray(data)) {
                    if (data[0]?.content) responseText = String(data[0].content);
                  } else if (data?.message?.content) {
                    responseText = String(data.message.content);
                  } else if (data?.message) {
                    responseText = String(data.message);
                  } else if (data?.reply) {
                    responseText = String(data.reply);
                  } else if (data?.answer) {
                    responseText = String(data.answer);
                  } else if (typeof data === "string") {
                    responseText = data;
                  }
                } catch (e) {
                  console.warn("Impossible de parser JSON (json). Trying text fallback:", e);
                  try {
                    const text = await resp.text();
                    console.log("🔍 DEBUG - Raw response text (json):", text);
                    if (text && text.trim().length > 0) responseText = text.trim();
                  } catch (te) {
                    console.error("🔍 DEBUG - Could not read response text", te);
                  }
                }
              }
            } else {
              console.error("🔍 DEBUG - No response received for JSON request");
            }
          }

          if (responseText) {
            const finalBotMessage: Message = {
              id: botMessageId,
              type: "bot",
              content: responseText,
              timestamp: new Date().toISOString(),
              isGenerating: false,
            };
            const finalMessages = [...updatedMessages, finalBotMessage];
            updateConversation(targetChatId, {
              messages: finalMessages,
              lastMessage: responseText.slice(0, 50) + (responseText.length > 50 ? "..." : ""),
            });
            setApiStatus({ status: "ok", message: "Réponse du backend reçue" });
          } else {
            console.warn("🔍 DEBUG - Aucun contenu lisible reçu du backend — utilisation du fallback mock");
            setApiStatus({ status: "error", message: "Pas de réponse valide du backend — bascule en mode test" });
            const fallback = await generateMockResponse(content);
            const finalBotMessage: Message = {
              id: botMessageId,
              type: "bot",
              content: fallback,
              timestamp: new Date().toISOString(),
              isGenerating: false,
            };
            const finalMessages = [...updatedMessages, finalBotMessage];
            updateConversation(targetChatId, {
              messages: finalMessages,
              lastMessage: fallback.slice(0, 50) + (fallback.length > 50 ? "..." : ""),
            });
          }
        } catch (err) {
          console.error("🔍 DEBUG - Erreur sendMessage:", err);
          setApiStatus({ status: "error", message: "Erreur réseau/back-end — mode test activé" });
          try {
            const fallback = await generateMockResponse(content);
            const finalBotMessage: Message = {
              id: botMessageId,
              type: "bot",
              content: fallback,
              timestamp: new Date().toISOString(),
              isGenerating: false,
            };
            const finalMessages = [...updatedMessages, finalBotMessage];
            updateConversation(targetChatId, {
              messages: finalMessages,
              lastMessage: fallback.slice(0, 50) + (fallback.length > 50 ? "..." : ""),
            });
          } catch (fallbackErr) {
            console.error("Erreur fallback mock:", fallbackErr);
            const errorBotMessage: Message = {
              id: botMessageId,
              type: "bot",
              content: "Désolé, une erreur est survenue lors du traitement de votre message. Veuillez réessayer.",
              timestamp: new Date().toISOString(),
              isGenerating: false,
            };
            const errorMessages = [...updatedMessages, errorBotMessage];
            updateConversation(targetChatId, {
              messages: errorMessages,
              lastMessage: "Erreur lors du traitement",
            });
          }
        } finally {
          setIsTyping(false);
        }
      } catch (error) {
        console.error("Erreur critique dans sendMessage:", error);
        setIsTyping(false);
        throw error;
      }
    },
    [conversations, currentChatId, updateConversation, generateChatId, generateMessageId, generateTitle, fetchWithTimeout]
  );

  /* Health check */
  useEffect(() => {
    let mounted = true;

    const checkApi = async () => {
      setApiStatus({ status: "checking", message: "Vérification de l'API..." });
      try {
        const resp = await fetchWithTimeout(`${API_BASE}/health`, {
          method: "GET",
          headers: getAuthHeaders(),
        }, 5000);
        if (!mounted) return;
        if (resp && resp.ok) {
          setApiStatus({ status: "ok", message: "API disponible" });
        } else if (resp) {
          setApiStatus({ status: "error", message: `API répond ${resp.status}` });
        } else {
          setApiStatus({ status: "error", message: "Impossible de joindre l'API (timeout/erreur réseau)" });
        }
      } catch (e) {
        if (!mounted) return;
        console.warn("API health check failed:", e);
        setApiStatus({ status: "error", message: "Impossible de joindre l'API (mode test)" });
      }
    };

    console.log("🔍 DEBUG - ChatProvider mounted. API_BASE =", API_BASE);
    checkApi();

    return () => {
      mounted = false;
    };
  }, [fetchWithTimeout]);

  useEffect(() => {
    if (conversations.length === 0) {
      newChat();
    }
  }, [conversations.length, newChat]);

  const contextValue: ChatContextType = useMemo(() => ({
    messages,
    isTyping,
    conversations,
    currentChatId,
    sendMessage,
    newChat,
    deleteChat,
    setCurrentChatId,
    clearChat,
    apiStatus,
  }), [
    messages,
    isTyping,
    conversations,
    currentChatId,
    sendMessage,
    newChat,
    deleteChat,
    setCurrentChatId,
    clearChat,
    apiStatus,
  ]);

  return <ChatContext.Provider value={contextValue}>{children}</ChatContext.Provider>;
};

/* Hook d'accès */
export const useChat = (): ChatContextType => {
  const context = useContext(ChatContext);
  if (!context) {
    throw new Error("useChat must be used within a ChatProvider");
  }
  return context;
};

export default ChatProvider;

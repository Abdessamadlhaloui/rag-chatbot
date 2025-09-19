// src/pages/UploadPage.tsx
import React, { useState, useRef, useCallback, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import Layout from "../components/common/Layout";
import {
  DocumentArrowUpIcon,
  DocumentIcon,
  DocumentTextIcon,
  XMarkIcon,
  CheckCircleIcon,
  ExclamationTriangleIcon,
  CloudArrowUpIcon,
  FolderOpenIcon,
  ArrowPathIcon,
  EyeIcon,
  TrashIcon,
} from "@heroicons/react/24/outline";

/**
 * NOTE:
 * - This component uploads each file to `${API_BASE}/chat/message/file`
 *   as multipart/form-data using XMLHttpRequest to track upload progress.
 * - It reads auth token from localStorage key "auth_token".
 * - Persists successful upload metadata to localStorage under "uploaded_documents"
 *   so the page doesn't "forget" uploads when navigating away and back.
 */

interface UploadedDocument {
  id: string;
  // file may be undefined for persisted items (cannot store File in localStorage)
  file?: File | null;
  fileName?: string;
  fileSize?: number;
  status: "uploading" | "processing" | "success" | "error";
  progress: number;
  error?: string;
  content?: string;
  wordCount?: number;
  pages?: number;
  // backend document id (if created)
  documentId?: number | null;
}

const TOKEN_STORAGE_KEY = "auth_token";
const PERSIST_KEY = "uploaded_documents";
const API_BASE = (import.meta as any).env?.VITE_API_URL || "http://localhost:8000/api/v1";
const MAX_FILE_SIZE = 50 * 1024 * 1024; // 50 MB (tunable)

const acceptedTypes: Record<
  string,
  { icon: React.ComponentType<any>; label: string; color: string }
> = {
  "application/pdf": { icon: DocumentIcon, label: "PDF", color: "text-red-500" },
  "text/plain": { icon: DocumentTextIcon, label: "TXT", color: "text-blue-500" },
  "application/msword": { icon: DocumentIcon, label: "DOC", color: "text-blue-600" },
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {
    icon: DocumentIcon,
    label: "DOCX",
    color: "text-blue-600",
  },
};

const formatFileSize = (bytes = 0): string => {
  if (!bytes) return "0 Bytes";
  const k = 1024;
  const sizes = ["Bytes", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(2))} ${sizes[i]}`;
};

const generateLocalId = (prefix = "doc"): string =>
  `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;

const isValidFileType = (file: File) => {
  const name = file.name.toLowerCase();
  return (
    Object.keys(acceptedTypes).includes(file.type) ||
    name.endsWith(".txt") ||
    name.endsWith(".pdf") ||
    name.endsWith(".doc") ||
    name.endsWith(".docx")
  );
};

const UploadPage: React.FC = () => {
  const [documents, setDocuments] = useState<UploadedDocument[]>([]);
  const [isDragOver, setIsDragOver] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [selectedDocument, setSelectedDocument] = useState<UploadedDocument | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Load persisted metadata on mount
  useEffect(() => {
    try {
      const raw = localStorage.getItem(PERSIST_KEY);
      if (raw) {
        const parsed: UploadedDocument[] = JSON.parse(raw);
        // ensure shape
        setDocuments(parsed.map((d) => ({ progress: d.progress ?? 100, ...d })));
      } else {
        // nothing persisted — keep initial
      }
    } catch (e) {
      console.warn("Failed to parse persisted uploads", e);
    }
  }, []);

  // Persist successful documents metadata when changed
  useEffect(() => {
    try {
      const toPersist = documents
        .filter((d) => d.status === "success")
        .map((d) => ({
          id: d.id,
          fileName: d.fileName ?? d.file?.name ?? "",
          fileSize: d.fileSize ?? d.file?.size ?? 0,
          status: d.status,
          progress: d.progress,
          content: d.content,
          wordCount: d.wordCount,
          pages: d.pages,
          documentId: d.documentId ?? null,
        }));
      localStorage.setItem(PERSIST_KEY, JSON.stringify(toPersist));
    } catch (e) {
      console.warn("Failed to persist uploads", e);
    }
  }, [documents]);

  // Helper to set or update a document in state
  const upsertDocument = useCallback((doc: UploadedDocument) => {
    setDocuments((prev) => {
      const idx = prev.findIndex((p) => p.id === doc.id);
      if (idx === -1) return [doc, ...prev];
      const copy = [...prev];
      copy[idx] = { ...copy[idx], ...doc };
      return copy;
    });
  }, []);

  // Remove doc
  const removeDocument = (docId: string) => {
    setDocuments((prev) => prev.filter((d) => d.id !== docId));
    // Also update persisted storage
    const raw = localStorage.getItem(PERSIST_KEY);
    if (raw) {
      try {
        const parsed: any[] = JSON.parse(raw);
        const filtered = parsed.filter((p) => p.id !== docId);
        localStorage.setItem(PERSIST_KEY, JSON.stringify(filtered));
      } catch { }
    }
  };

  // Retry logic: only for failed items that still have a File object
  const retryUpload = async (docId: string) => {
    const doc = documents.find((d) => d.id === docId);
    if (!doc) return;
    if (!doc.file) {
      // cannot retry persisted items without original File - user must re-upload
      upsertDocument({ ...doc, error: "Impossible de relancer: le fichier original n'est pas disponible", status: "error" });
      return;
    }
    await uploadSingleFile(doc.file, docId);
  };

  // Core uploader using XMLHttpRequest to track progress
  const uploadSingleFile = (file: File, existingId?: string): Promise<UploadedDocument> => {
    return new Promise((resolve, reject) => {
      const id = existingId ?? generateLocalId();
      const docMeta: UploadedDocument = {
        id,
        file,
        fileName: file.name,
        fileSize: file.size,
        status: "uploading",
        progress: 0,
      };
      upsertDocument(docMeta);

      // simple client-side checks
      if (file.size > MAX_FILE_SIZE) {
        const err = "Fichier trop volumineux (> 50MB)";
        upsertDocument({ ...docMeta, status: "error", progress: 0, error: err });
        return reject(new Error(err));
      }

      const token = localStorage.getItem(TOKEN_STORAGE_KEY);
      // Build FormData expected by backend: message + file (+ optional chat_id)
      const form = new FormData();
      form.append("message", `Document upload: ${file.name}`);
      form.append("chat_id", ""); // optional, backend will create conversation if missing
      form.append("file", file, file.name);

      const xhr = new XMLHttpRequest();
      const url = `${API_BASE}/chat/message/file`;

      xhr.open("POST", url, true);

      // Set Authorization if token present
      if (token) {
        xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      }

      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable) {
          const percent = Math.round((ev.loaded / ev.total) * 100);
          upsertDocument({ ...docMeta, progress: percent });
        } else {
          // fallback progress increment
          upsertDocument((prev) => ({ ...docMeta, progress: Math.min((docMeta.progress ?? 0) + 10, 95) }));
        }
      };

      xhr.onreadystatechange = () => {
        if (xhr.readyState === 4) {
          // Completed
          if (xhr.status >= 200 && xhr.status < 300) {
            let data: any = {};
            try {
              data = JSON.parse(xhr.responseText || "{}");
            } catch (e) {
              console.warn("Failed to parse upload response JSON", e);
            }

            // Determine backend's returned document id (multiple possible shapes)
            const backendDocId =
              data?.file_processed?.document_id ??
              data?.document_id ??
              data?.result?.document_id ??
              data?.documentId ??
              null;

            const assistantMessage = data?.message ?? data?.msg ?? "Fichier reçu et processeur lancé.";

            const successDoc: UploadedDocument = {
              id,
              file: null, // we drop the File after success to allow persistence
              fileName: file.name,
              fileSize: file.size,
              status: "success",
              progress: 100,
              content: data?.file_processed?.content ?? data?.content ?? undefined,
              wordCount: data?.file_processed?.word_count ?? undefined,
              pages: data?.file_processed?.pages ?? undefined,
              documentId: typeof backendDocId === "number" ? backendDocId : backendDocId ? Number(backendDocId) : null,
            };

            upsertDocument(successDoc);
            setIsProcessing(false);
            resolve(successDoc);
          } else {
            // try to parse error body
            let body: any = {};
            try {
              body = JSON.parse(xhr.responseText || "{}");
            } catch { }
            const msg =
              body?.detail || body?.error || body?.message || `Upload failed with status ${xhr.status}`;
            const errDoc: UploadedDocument = {
              id,
              file,
              fileName: file.name,
              fileSize: file.size,
              status: "error",
              progress: 0,
              error: String(msg),
            };
            upsertDocument(errDoc);
            setIsProcessing(false);
            reject(new Error(String(msg)));
          }
        }
      };

      xhr.onerror = (ev) => {
        const errDoc: UploadedDocument = {
          id,
          file,
          fileName: file.name,
          fileSize: file.size,
          status: "error",
          progress: 0,
          error: "Erreur réseau pendant l'upload",
        };
        upsertDocument(errDoc);
        setIsProcessing(false);
        reject(new Error("Network error"));
      };

      xhr.ontimeout = () => {
        const errDoc: UploadedDocument = {
          id,
          file,
          fileName: file.name,
          fileSize: file.size,
          status: "error",
          progress: 0,
          error: "Délai d'upload dépassé",
        };
        upsertDocument(errDoc);
        setIsProcessing(false);
        reject(new Error("Timeout"));
      };

      // set a reasonable timeout (ms)
      xhr.timeout = 120000; // 2 minutes

      setIsProcessing(true);
      xhr.send(form);
    });
  };

  // Process given FileList / files array sequentially (to avoid simultaneous large uploads)
  const processDocuments = useCallback(
    async (files: FileList | File[]) => {
      const fileArray = Array.from(files);
      for (const file of fileArray) {
        if (!isValidFileType(file)) {
          const errDoc: UploadedDocument = {
            id: generateLocalId(),
            file,
            fileName: file.name,
            fileSize: file.size,
            status: "error",
            progress: 0,
            error: `Type de fichier non supporté: ${file.type || "inconnu"}`,
          };
          upsertDocument(errDoc);
          continue;
        }

        const localId = generateLocalId();
        // optimistic extraction preview (client-side - optional)
        try {
          // for text files provide preview instantly
          if (file.type === "text/plain" || file.name.toLowerCase().endsWith(".txt")) {
            const text = await file.text();
            upsertDocument({
              id: localId,
              file,
              fileName: file.name,
              fileSize: file.size,
              status: "uploading",
              progress: 0,
              content: text.slice(0, 2000),
              wordCount: text.trim().split(/\s+/).length,
            });
          } else {
            upsertDocument({
              id: localId,
              file,
              fileName: file.name,
              fileSize: file.size,
              status: "uploading",
              progress: 0,
            });
          }

          // perform upload (await)
          await uploadSingleFile(file, localId);
        } catch (err) {
          console.error("Upload error:", err);
          // uploadSingleFile already sets state on error
        }
      }
      setIsProcessing(false);
    },
    [upsertDocument]
  );

  // Input handlers
  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (files && files.length > 0) {
      processDocuments(files);
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
    const files = e.dataTransfer.files;
    if (files.length > 0) processDocuments(files);
  };

  // Small helpers for rendering
  const getStatusIcon = (status: UploadedDocument["status"]) => {
    switch (status) {
      case "success":
        return <CheckCircleIcon className="w-5 h-5 text-green-500" />;
      case "error":
        return <ExclamationTriangleIcon className="w-5 h-5 text-red-500" />;
      case "processing":
        return <ArrowPathIcon className="w-5 h-5 text-blue-500 animate-spin" />;
      default:
        return <CloudArrowUpIcon className="w-5 h-5 text-gray-500" />;
    }
  };

  const getFileIcon = (file?: File | null, fileName?: string) => {
    const t = file?.type ?? "";
    const config = acceptedTypes[t];
    return config ? config.icon : DocumentIcon;
  };

  const getFileColor = (file?: File | null, fileName?: string) => {
    const t = file?.type ?? "";
    const config = acceptedTypes[t];
    return config?.color || "text-gray-500";
  };

  const clearAllDocuments = () => {
    setDocuments([]);
    localStorage.removeItem(PERSIST_KEY);
  };

  const successfulDocuments = documents.filter((d) => d.status === "success");

  return (
    <Layout>
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6 }}
        className="h-[calc(100vh-4rem)] bg-gradient-to-br from-gray-900 via-gray-950 to-gray-950 p-6"
      >
        <div className="max-w-6xl mx-auto">
          {/* Header */}
          <motion.div initial={{ opacity: 0, y: -20 }} animate={{ opacity: 1, y: 0 }} className="mb-8 text-center">
            <h1 className="mb-4 text-4xl font-bold text-white">Upload de Documents</h1>
            <p className="text-xl text-gray-300">
              Ajoutez vos documents PDF, TXT, DOC pour alimenter votre chatbot RAG
            </p>

            {successfulDocuments.length > 0 && (
              <div className="inline-flex items-center px-4 py-2 mt-4 text-sm font-medium text-green-100 bg-green-600 rounded-full">
                <CheckCircleIcon className="w-4 h-4 mr-2" />
                {successfulDocuments.length} document(s) prêt(s) pour le chat
              </div>
            )}
          </motion.div>

          <div className="grid grid-cols-1 gap-8 lg:grid-cols-3">
            {/* Upload zone */}
            <div className="lg:col-span-2">
              <motion.div
                initial={{ opacity: 0, scale: 0.95 }}
                animate={{ opacity: 1, scale: 1 }}
                className={`relative border-2 border-dashed rounded-2xl p-12 text-center transition-all duration-300 ${isDragOver ? "border-blue-500 bg-blue-500/10 scale-105" : "border-gray-600 bg-gray-800/50 hover:border-gray-500 hover:bg-gray-800/70"
                  }`}
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
              >
                <motion.div animate={{ y: isDragOver ? -10 : 0 }} transition={{ duration: 0.2 }}>
                  <DocumentArrowUpIcon className="w-16 h-16 mx-auto mb-6 text-gray-400" />

                  <h3 className="mb-2 text-xl font-semibold text-white">{isDragOver ? "Relâchez pour uploader" : "Glissez vos documents ici"}</h3>

                  <p className="mb-6 text-gray-400">Formats supportés: PDF, TXT, DOC, DOCX (max 50MB)</p>

                  <button
                    onClick={() => fileInputRef.current?.click()}
                    disabled={isProcessing}
                    className="inline-flex items-center px-6 py-3 text-white transition-colors duration-200 bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <FolderOpenIcon className="w-5 h-5 mr-2" />
                    Sélectionner des fichiers
                  </button>
                </motion.div>

                <input ref={fileInputRef} type="file" multiple accept=".pdf,.txt,.doc,.docx" onChange={handleFileSelect} className="hidden" />
              </motion.div>

              <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 }} className="grid grid-cols-2 gap-4 mt-6 md:grid-cols-4">
                {Object.entries(acceptedTypes).map(([type, config]) => (
                  <div key={type} className="flex items-center p-4 space-x-3 bg-gray-800/50 rounded-xl">
                    <config.icon className={`w-8 h-8 ${config.color}`} />
                    <div>
                      <p className="font-medium text-white">{config.label}</p>
                      <p className="text-xs text-gray-400">Supporté</p>
                    </div>
                  </div>
                ))}
              </motion.div>
            </div>

            {/* Documents list */}
            <div className="lg:col-span-1">
              <div className="sticky top-6">
                <div className="flex items-center justify-between mb-4">
                  <h3 className="text-lg font-semibold text-white">Documents ({documents.length})</h3>
                  {documents.length > 0 && (
                    <button onClick={clearAllDocuments} className="flex items-center space-x-1 text-sm text-red-400 hover:text-red-300">
                      <TrashIcon className="w-4 h-4" />
                      <span>Tout effacer</span>
                    </button>
                  )}
                </div>

                <div className="space-y-3 overflow-y-auto max-h-96">
                  <AnimatePresence>
                    {documents.map((doc) => {
                      const FileIcon = getFileIcon(doc.file ?? null, doc.fileName);
                      const fileColor = getFileColor(doc.file ?? null, doc.fileName);
                      const fileName = doc.file?.name ?? doc.fileName ?? "Fichier";
                      const fileSize = doc.file?.size ?? doc.fileSize ?? 0;

                      return (
                        <motion.div key={doc.id} initial={{ opacity: 0, x: 20 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -20 }} className="p-4 bg-gray-800/70 rounded-xl">
                          <div className="flex items-start justify-between mb-2">
                            <div className="flex items-center flex-1 min-w-0 space-x-3">
                              <FileIcon className={`w-6 h-6 ${fileColor} flex-shrink-0`} />
                              <div className="flex-1 min-w-0">
                                <p className="text-sm font-medium text-white truncate">{fileName}</p>
                                <p className="text-xs text-gray-400">
                                  {formatFileSize(fileSize)}
                                  {doc.wordCount && ` • ${doc.wordCount} mots`}
                                  {doc.pages && ` • ${doc.pages} pages`}
                                </p>
                              </div>
                            </div>

                            <div className="flex items-center space-x-2">
                              {getStatusIcon(doc.status)}

                              {doc.status === "error" && (
                                <button onClick={() => retryUpload(doc.id)} className="text-xs text-blue-400 hover:text-blue-300">
                                  Réessayer
                                </button>
                              )}

                              <button onClick={() => removeDocument(doc.id)} className="text-gray-400 hover:text-red-400">
                                <XMarkIcon className="w-4 h-4" />
                              </button>
                            </div>
                          </div>

                          {/* Progress */}
                          {(doc.status === "uploading" || doc.status === "processing") && (
                            <div className="mb-2">
                              <div className="flex items-center justify-between mb-1">
                                <span className="text-xs text-gray-400">{doc.status === "processing" ? "Traitement..." : "Upload..."}</span>
                                <span className="text-xs text-gray-400">{Math.round(doc.progress)}%</span>
                              </div>
                              <div className="w-full h-2 bg-gray-700 rounded-full">
                                <motion.div className="h-2 bg-blue-500 rounded-full" initial={{ width: 0 }} animate={{ width: `${doc.progress}%` }} transition={{ duration: 0.3 }} />
                              </div>
                            </div>
                          )}

                          {doc.error && <p className="mt-2 text-xs text-red-400">{doc.error}</p>}

                          {doc.status === "success" && (
                            <div className="flex items-center justify-between mt-2">
                              <div className="text-xs text-gray-300">
                                {doc.documentId ? `Document ID: ${doc.documentId}` : "Prêt pour indexation"}
                              </div>
                              {doc.content && (
                                <button onClick={() => setSelectedDocument(doc)} className="flex items-center space-x-1 text-xs text-blue-400 hover:text-blue-300">
                                  <EyeIcon className="w-3 h-3" />
                                  <span>Aperçu</span>
                                </button>
                              )}
                            </div>
                          )}
                        </motion.div>
                      );
                    })}
                  </AnimatePresence>

                  {documents.length === 0 && (
                    <div className="py-8 text-center text-gray-500">
                      <DocumentIcon className="w-12 h-12 mx-auto mb-2 opacity-50" />
                      <p>Aucun document uploadé</p>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Preview modal */}
        <AnimatePresence>
          {selectedDocument && (
            <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70" onClick={() => setSelectedDocument(null)}>
              <motion.div initial={{ scale: 0.9, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.9, opacity: 0 }} className="w-full max-w-4xl bg-gray-800 rounded-2xl shadow-2xl max-h-[80vh] flex flex-col" onClick={(e) => e.stopPropagation()}>
                <div className="flex items-center justify-between p-6 border-b border-gray-700">
                  <h3 className="text-xl font-semibold text-white">Aperçu: {selectedDocument.fileName ?? selectedDocument.file?.name}</h3>
                  <button onClick={() => setSelectedDocument(null)} className="text-gray-400 hover:text-white">
                    <XMarkIcon className="w-6 h-6" />
                  </button>
                </div>

                <div className="flex-1 p-6 overflow-y-auto">
                  <pre className="font-mono text-sm text-gray-300 whitespace-pre-wrap">{selectedDocument.content?.substring(0, 2000)}{selectedDocument.content && selectedDocument.content.length > 2000 && "..."}</pre>
                </div>
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>
      </motion.div>
    </Layout>
  );
};

export default UploadPage;

import React, { useState, useRef } from 'react';
import { motion } from 'framer-motion';
import {
  PaperAirplaneIcon,
  PaperClipIcon,
  MicrophoneIcon,
  PhotoIcon,
  DocumentIcon,
  XMarkIcon
} from '@heroicons/react/24/outline';

interface InputBoxProps {
  onSendMessage: (message: string, file?: File | null) => Promise<void>;
}

const InputBox: React.FC<InputBoxProps> = ({ onSendMessage }) => {
  const [message, setMessage] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [isRecording, setIsRecording] = useState(false);
  const [isDragOver, setIsDragOver] = useState(false);
  const [isFocused, setIsFocused] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();

    if (!message.trim() && !file) {
      return;
    }

    if (isSending) {
      return; // Prevent multiple submissions
    }

    setIsSending(true);
    setError(null);

    try {
      await onSendMessage(message.trim(), file);
      // Only clear inputs if message was sent successfully
      setMessage('');
      setFile(null);
      if (textareaRef.current) {
        textareaRef.current.style.height = 'auto';
      }
    } catch (error) {
      console.error('Failed to send message:', error);
      const errorMessage = error instanceof Error ? error.message : 'Failed to send message';
      setError(errorMessage);
      // Don't clear inputs so user can retry
    } finally {
      setIsSending(false);
    }
  };

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const selectedFile = e.target.files?.[0];
    if (selectedFile) {
      setFile(selectedFile);
      setError(null); // Clear any previous errors
    }
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !isSending) {
      e.preventDefault();
      handleSubmit(e as any);
    }
  };

  const handleTextareaChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setMessage(e.target.value);
    setError(null); // Clear error when user starts typing

    // Auto-resize textarea
    const textarea = e.target;
    textarea.style.height = 'auto';
    textarea.style.height = Math.min(textarea.scrollHeight, 120) + 'px';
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

    const droppedFile = e.dataTransfer.files[0];
    if (droppedFile) {
      setFile(droppedFile);
      setError(null);
    }
  };

  const getFileIcon = (file: File) => {
    if (file.type.startsWith('image/')) return PhotoIcon;
    if (file.type.includes('pdf') || file.type.includes('document')) return DocumentIcon;
    return DocumentIcon;
  };

  const formatFileSize = (bytes: number) => {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  return (
    <div className="relative">
      <style jsx>{`
        .gradient-border {
          position: relative;
          border-radius: 1rem;
          padding: 1px;
          background: linear-gradient(135deg, 
            #667eea 0%, 
            #764ba2 25%, 
            #f093fb 50%, 
            #f5576c 75%, 
            #4facfe 100%);
          background-size: 200% 200%;
          animation: gradientShift 3s ease-in-out infinite;
        }
        
        .gradient-border::before {
          content: '';
          position: absolute;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          border-radius: 1rem;
          padding: 1px;
          background: linear-gradient(135deg, 
            rgba(102, 126, 234, 0.8) 0%, 
            rgba(118, 75, 162, 0.8) 25%, 
            rgba(240, 147, 251, 0.8) 50%, 
            rgba(245, 87, 108, 0.8) 75%, 
            rgba(79, 172, 254, 0.8) 100%);
          background-size: 200% 200%;
          animation: gradientShift 3s ease-in-out infinite reverse;
          opacity: 0;
          transition: opacity 0.3s ease;
          pointer-events: none;
        }
        
        .gradient-border.focused::before {
          opacity: 1;
        }
        
        .gradient-border.focused::after {
          content: '';
          position: absolute;
          top: -4px;
          left: -4px;
          right: -4px;
          bottom: -4px;
          border-radius: 1.25rem;
          background: linear-gradient(135deg, 
            rgba(102, 126, 234, 0.3) 0%, 
            rgba(118, 75, 162, 0.3) 25%, 
            rgba(240, 147, 251, 0.3) 50%, 
            rgba(245, 87, 108, 0.3) 75%, 
            rgba(79, 172, 254, 0.3) 100%);
          background-size: 200% 200%;
          animation: gradientShift 3s ease-in-out infinite;
          filter: blur(8px);
          z-index: -1;
          pointer-events: none;
        }
        
        @keyframes gradientShift {
          0% {
            background-position: 0% 50%;
          }
          50% {
            background-position: 100% 50%;
          }
          100% {
            background-position: 0% 50%;
          }
        }
      `}</style>

      {/* Error Message */}
      {error && (
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="mb-3 p-3 bg-red-500/10 border border-red-500/30 rounded-xl text-red-400 text-sm"
        >
          <div className="flex items-center justify-between">
            <span>{error}</span>
            <button
              onClick={() => setError(null)}
              className="text-red-400 hover:text-red-300"
            >
              <XMarkIcon className="w-4 h-4" />
            </button>
          </div>
        </motion.div>
      )}

      <motion.form
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4 }}
        onSubmit={handleSubmit}
        className="relative"
      >
        {/* Drag and Drop Overlay */}
        {isDragOver && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            className="absolute inset-0 z-10 flex items-center justify-center border-2 border-blue-500 border-dashed bg-blue-500/10 rounded-2xl"
          >
            <div className="text-center">
              <DocumentIcon className="w-12 h-12 mx-auto mb-2 text-blue-500" />
              <p className="font-medium text-blue-700">Déposez votre fichier ici</p>
            </div>
          </motion.div>
        )}

        {/* Gradient Border Container */}
        <div className={`gradient-border ${isFocused ? 'focused' : ''}`}>
          <div
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            className="relative z-10 flex items-end p-2 space-x-3 transition-all duration-200 bg-gray-800 shadow-lg rounded-2xl"
          >
            {/* File Upload Button */}
            <motion.button
              whileHover={{ scale: 1.05 }}
              whileTap={{ scale: 0.95 }}
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={isSending}
              className={`flex-shrink-0 p-3 m-2 text-gray-300 transition-colors duration-200 hover:text-blue-500 hover:bg-gray-700 rounded-xl ${isSending ? 'opacity-50 cursor-not-allowed' : ''
                }`}
              title="Joindre un fichier"
            >
              <PaperClipIcon className="w-6 h-6" />
            </motion.button>

            {/* Text Input */}
            <div className="flex-1 py-3">
              <textarea
                ref={textareaRef}
                value={message}
                onChange={handleTextareaChange}
                onKeyPress={handleKeyPress}
                onFocus={() => setIsFocused(true)}
                onBlur={() => setIsFocused(false)}
                disabled={isSending}
                placeholder={
                  isSending
                    ? "Envoi en cours..."
                    : "Tapez votre message ici... (Entrée pour envoyer, Maj+Entrée pour nouvelle ligne)"
                }
                className={`w-full py-1 text-white placeholder-gray-500 bg-transparent border-none resize-none max-h-56 focus:outline-none ${isSending ? 'opacity-50' : ''
                  }`}
                rows={2}
              />
            </div>

            {/* Voice Recording Button */}
            <motion.button
              whileHover={{ scale: 1.05 }}
              whileTap={{ scale: 0.95 }}
              type="button"
              onClick={() => setIsRecording(!isRecording)}
              disabled={isSending}
              className={`flex-shrink-0 p-3 transition-all duration-200 rounded-xl m-2 ${isRecording
                ? 'text-red-400 bg-red-900/20 animate-pulse'
                : 'text-gray-400 hover:text-blue-500 hover:bg-gray-700'
                } ${isSending ? 'opacity-50 cursor-not-allowed' : ''}`}
              title={isRecording ? "Arrêter l'enregistrement" : "Enregistrer un message vocal"}
            >
              <MicrophoneIcon className="w-6 h-6" />
            </motion.button>

            {/* Send Button */}
            <motion.button
              whileHover={!isSending ? { scale: 1.05 } : {}}
              whileTap={!isSending ? { scale: 0.95 } : {}}
              type="submit"
              disabled={(!message.trim() && !file) || isSending}
              className={`flex-shrink-0 p-3 rounded-xl m-2 transition-all duration-200 ${(message.trim() || file) && !isSending
                ? 'text-white bg-gradient-to-r from-blue-500 to-purple-600 hover:from-blue-600 hover:to-purple-700 shadow-lg'
                : 'text-white bg-gradient-to-r from-blue-500 to-purple-600 opacity-50 cursor-not-allowed'
                }`}
              title={isSending ? "Envoi en cours..." : "Envoyer le message"}
            >
              {isSending ? (
                <div className="w-6 h-6 border-2 border-white border-t-transparent rounded-full animate-spin" />
              ) : (
                <PaperAirplaneIcon className="w-6 h-6" />
              )}
            </motion.button>
          </div>
        </div>

        {/* File Display */}
        {file && (
          <motion.div
            initial={{ opacity: 0, scale: 0.9, y: 10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            transition={{ duration: 0.3 }}
            className="flex items-center justify-between p-4 mt-3 border border-blue-500/30 bg-blue-500/10 rounded-xl"
          >
            <div className="flex items-center space-x-3">
              {React.createElement(getFileIcon(file), {
                className: "h-8 w-8 text-blue-400 flex-shrink-0"
              })}
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium text-blue-300 truncate">{file.name}</p>
                <p className="text-xs text-blue-400">{formatFileSize(file.size)}</p>
              </div>
            </div>
            <motion.button
              whileHover={{ scale: 1.1 }}
              whileTap={{ scale: 0.9 }}
              type="button"
              onClick={() => setFile(null)}
              disabled={isSending}
              className={`p-1 text-blue-400 transition-colors duration-200 hover:text-red-400 ${isSending ? 'opacity-50 cursor-not-allowed' : ''
                }`}
              title="Supprimer le fichier"
            >
              <XMarkIcon className="w-5 h-5" />
            </motion.button>
          </motion.div>
        )}

        {/* Recording Indicator */}
        {isRecording && (
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            className="flex items-center p-4 mt-3 space-x-3 border border-red-500/30 bg-red-500/10 rounded-xl"
          >
            <div className="w-3 h-3 bg-red-500 rounded-full animate-pulse"></div>
            <span className="font-medium text-red-400">Enregistrement en cours...</span>
            <div className="flex-1"></div>
            <button
              type="button"
              onClick={() => setIsRecording(false)}
              className="text-red-400 transition-colors duration-200 hover:text-red-300"
            >
              Arrêter
            </button>
          </motion.div>
        )}

        {/* Hidden File Input */}
        <input
          ref={fileInputRef}
          type="file"
          onChange={handleFileSelect}
          accept=".pdf,.docx,.txt,.doc,.rtf,.odt"
          className="hidden"
          disabled={isSending}
        />
      </motion.form>
    </div>
  );
};

export default InputBox;
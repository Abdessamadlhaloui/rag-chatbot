// src/components/chat/MessageItem.tsx - Fixed version
import React from 'react';
import { motion } from 'framer-motion';
import {
  UserIcon,
  DocumentIcon,
  PhotoIcon,
  ClipboardDocumentIcon
} from '@heroicons/react/24/outline';

interface Message {
  id: number | string;
  type: 'user' | 'bot' | 'system';
  content: string;
  file?: File;
  timestamp: string | Date | number; // Allow multiple timestamp formats
  isGenerating?: boolean;
}

interface MessageItemProps {
  message: Message;
}

// Composant pour l'indicateur de frappe
const TypingIndicator: React.FC = () => (
  <div className="flex items-center space-x-2 text-gray-400">
    <div className="flex space-x-1">
      <motion.div
        className="w-2 h-2 bg-gray-500 rounded-full"
        animate={{ scale: [1, 1.2, 1] }}
        transition={{ duration: 1, repeat: Infinity, delay: 0 }}
      />
      <motion.div
        className="w-2 h-2 bg-gray-500 rounded-full"
        animate={{ scale: [1, 1.2, 1] }}
        transition={{ duration: 1, repeat: Infinity, delay: 0.2 }}
      />
      <motion.div
        className="w-2 h-2 bg-gray-500 rounded-full"
        animate={{ scale: [1, 1.2, 1] }}
        transition={{ duration: 1, repeat: Infinity, delay: 0.4 }}
      />
    </div>
    <span className="text-sm">  </span>
  </div>
);

const MessageItem: React.FC<MessageItemProps> = ({ message }) => {
  const isUser = message.type === 'user';
  const isBot = message.type === 'bot';
  const isSystem = message.type === 'system';

  const getFileIcon = (file: File) => {
    if (file.type.startsWith('image/')) return PhotoIcon;
    if (file.type.includes('pdf') || file.type.includes('document')) return DocumentIcon;
    return ClipboardDocumentIcon;
  };

  // Fixed formatTime function to handle different timestamp formats
  const formatTime = (timestamp: string | Date | number): string => {
    try {
      let date: Date;

      // Handle different timestamp formats
      if (typeof timestamp === 'string') {
        // If it's an ISO string or date string
        date = new Date(timestamp);
      } else if (typeof timestamp === 'number') {
        // If it's a Unix timestamp (seconds or milliseconds)
        date = new Date(timestamp > 1000000000000 ? timestamp : timestamp * 1000);
      } else if (timestamp instanceof Date) {
        // If it's already a Date object
        date = timestamp;
      } else {
        // Fallback to current time
        console.warn('Invalid timestamp format:', timestamp);
        date = new Date();
      }

      // Check if date is valid
      if (isNaN(date.getTime())) {
        console.warn('Invalid timestamp:', timestamp);
        return new Date().toLocaleTimeString('fr-FR', {
          hour: '2-digit',
          minute: '2-digit'
        });
      }

      return date.toLocaleTimeString('fr-FR', {
        hour: '2-digit',
        minute: '2-digit'
      });
    } catch (error) {
      console.error('Error formatting timestamp:', timestamp, error);
      return new Date().toLocaleTimeString('fr-FR', {
        hour: '2-digit',
        minute: '2-digit'
      });
    }
  };

  // Message système
  if (isSystem) {
    return (
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3 }}
        className="flex justify-center my-6"
      >
        <div className="px-4 py-2 text-sm text-gray-400 border rounded-full bg-gray-800/50 border-gray-700/50">
          {message.content}
        </div>
      </motion.div>
    );
  }

  // Messages utilisateur et bot
  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, type: "spring", stiffness: 100 }}
      className={`flex ${isUser ? 'justify-end' : 'justify-start'} mb-6`}
    >
      <div className={`flex items-start space-x-3 max-w-[85%]`}>
        {/* Contenu du message */}
        <div className={`flex flex-col ${isUser ? 'items-end' : 'items-start'} space-y-2`}>
          {/* Message Bubble */}
          <motion.div
            whileHover={{ scale: 1.01 }}
            className={`relative px-4 py-3 rounded-2xl shadow-lg backdrop-blur-sm ${isUser
              ? 'bg-gradient-to-br from-gray-700 to-gray-600 text-white rounded-br-none'
              : 'bg-gray-800/80 border border-gray-700/50 text-gray-100 rounded-bl-none'
              }`}
          >
            {/* Message content or typing indicator */}
            {message.isGenerating ? (
              <TypingIndicator />
            ) : (
              <>
                {/* File attachment display */}
                {message.file && (
                  <motion.div
                    initial={{ opacity: 0, scale: 0.9 }}
                    animate={{ opacity: 1, scale: 1 }}
                    className="flex items-center p-3 mb-3 border rounded-tr-none bg-black/20 border-white/10 rounded-xl"
                  >
                    {React.createElement(getFileIcon(message.file), {
                      className: "h-5 w-5 mr-2 flex-shrink-0"
                    })}
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium truncate">{message.file.name}</p>
                      <p className="text-xs opacity-75">
                        {(message.file.size / 1024).toFixed(1)} KB
                      </p>
                    </div>
                  </motion.div>
                )}

                {/* Message text */}
                <div className="text-sm leading-relaxed whitespace-pre-wrap">
                  {message.content}
                </div>

                {/* Message enhancements for bot messages */}
                {isBot && !message.isGenerating && (
                  <div className="flex items-center justify-between pt-2 mt-3 border-t border-gray-700/30">
                    <span className="text-xs text-gray-400">
                      Réponse générée
                    </span>
                    <div className="flex space-x-2">
                      <motion.button
                        whileHover={{ scale: 1.1 }}
                        whileTap={{ scale: 0.9 }}
                        className="p-1 text-gray-400 transition-colors hover:text-green-400"
                        title="Copier la réponse"
                        onClick={() => navigator.clipboard.writeText(message.content)}
                      >
                        <ClipboardDocumentIcon className="w-4 h-4" />
                      </motion.button>
                    </div>
                  </div>
                )}
              </>
            )}
          </motion.div>

          {/* Timestamp */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.2 }}
            className={`text-xs text-gray-500 ${isUser ? 'text-right' : 'text-left'}`}
          >
            {formatTime(message.timestamp)}
          </motion.div>
        </div>

        {/* Avatar utilisateur en bas à droite (seulement pour les messages utilisateur) */}
        {isUser && (
          <motion.div
            whileHover={{ scale: 1.05 }}
            className="flex items-center self-end justify-center flex-shrink-0 w-8 h-8 rounded-full shadow-lg bg-gradient-to-br from-gray-500 to-gray-600"
          >
            <UserIcon className="w-4 h-4 text-white" />
          </motion.div>
        )}
      </div>
    </motion.div>
  );
};

export default MessageItem;
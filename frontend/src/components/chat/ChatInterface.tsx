import React, { useRef, useEffect } from 'react';
import { motion } from 'framer-motion';
import { useChat } from '../../contexts/ChatProvider';
import MessageList from './MessageList';
import InputBox from './InputBox';

const ChatInterface: React.FC = () => {
  const { messages, sendMessage, isTyping, apiStatus } = useChat();
  const messagesEndRef = useRef<HTMLDivElement>(null);

  // Auto-scroll vers le bas quand de nouveaux messages arrivent
  useEffect(() => {
    if (messagesEndRef.current) {
      messagesEndRef.current.scrollIntoView({ behavior: 'smooth' });
    }
  }, [messages, isTyping]);

  return (
    <div className="flex flex-col h-full max-w-4xl mx-auto">
      {/* Header with API Status */}
      <motion.div
        initial={{ opacity: 0, y: -20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5 }}
        className="flex-shrink-0 p-4 text-center border-b border-gray-200/10"
      >
        {/* API Status Indicator */}
        <div className="flex items-center justify-center space-x-2 text-sm">
          <div
            className={`w-2 h-2 rounded-full ${apiStatus.status === 'ok'
              ? 'bg-green-500'
              : apiStatus.status === 'error'
                ? 'bg-red-500'
                : 'bg-yellow-500 animate-pulse'
              }`}
          />
          <span
            className={`${apiStatus.status === 'ok'
              ? 'text-green-400'
              : apiStatus.status === 'error'
                ? 'text-red-400'
                : 'text-yellow-400'
              }`}
          >
            {apiStatus.message}
          </span>
        </div>
      </motion.div>

      {/* Messages Area */}
      <div className="flex-1 px-6 py-4 overflow-y-auto">
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.5, delay: 0.2 }}
        >
          {messages.length === 0 ? (
            <div className="flex items-center justify-center h-full">
              <motion.div
                initial={{ scale: 0.9, opacity: 0 }}
                animate={{ scale: 1, opacity: 1 }}
                transition={{ duration: 0.5 }}
                className="text-center text-gray-400"
              >
                <div className="mb-4 text-6xl">💬</div>
                <h3 className="mb-2 text-xl font-semibold">Commencez une conversation</h3>
                <p className="mb-4">Tapez votre message ci-dessous pour commencer à discuter avec l'IA.</p>
                {apiStatus.status === 'error' && (
                  <div className="p-3 mt-4 bg-yellow-500/10 border border-yellow-500/30 rounded-lg">
                    <p className="text-sm text-yellow-400">
                      🔧 Mode test activé - Les réponses sont simulées localement
                    </p>
                  </div>
                )}
              </motion.div>
            </div>
          ) : (
            <>
              <MessageList messages={messages} />
              {/* Typing indicator */}
              {isTyping && (
                <motion.div
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -10 }}
                  className="flex items-center space-x-2 mt-4 mb-2"
                >
                  <div className="flex items-center space-x-1 px-4 py-3 bg-gray-800/50 rounded-2xl">
                    <div className="flex space-x-1">
                      <div className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
                      <div className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
                      <div className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
                    </div>
                    <span className="ml-2 text-sm text-gray-400">L'IA réfléchit...</span>
                  </div>
                </motion.div>
              )}
            </>
          )}

          {/* Référence pour l'auto-scroll */}
          <div ref={messagesEndRef} />
        </motion.div>
      </div>

      {/* Input Area */}
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5, delay: 0.4 }}
        className="flex-shrink-0 p-6 border-t border-gray-200/10"
      >
        <InputBox onSendMessage={sendMessage} />
      </motion.div>
    </div>
  );
};

export default ChatInterface;
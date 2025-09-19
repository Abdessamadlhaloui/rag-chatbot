from typing import List, Dict, Any, Optional
import re
import logging
from functools import lru_cache

logger = logging.getLogger(__name__)


class TextProcessor:    
    def __init__(self):
        self.stop_words_fr = {
            'le', 'de', 'et', 'à', 'un', 'il', 'être', 'et', 'en', 'avoir', 'que', 'pour',
            'dans', 'ce', 'son', 'une', 'sur', 'avec', 'ne', 'se', 'pas', 'tout', 'plus',
            'par', 'grand', 'en', 'une', 'être', 'et', 'à', 'il', 'avoir', 'ne', 'je', 'son',
            'que', 'se', 'qui', 'ce', 'dans', 'en', 'du', 'elle', 'au', 'de', 'le', 'un', 'à'
        }
        
        self.stop_words_en = {
            'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of', 'with',
            'by', 'from', 'up', 'about', 'into', 'through', 'during', 'before', 'after', 'above',
            'below', 'between', 'among', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have',
            'has', 'had', 'do', 'does', 'did', 'will', 'would', 'could', 'should', 'may', 'might',
            'must', 'can', 'this', 'that', 'these', 'those', 'i', 'you', 'he', 'she', 'it', 'we',
            'they', 'me', 'him', 'her', 'us', 'them', 'my', 'your', 'his', 'its', 'our', 'their'
        }
    
    def clean_text(self, text: str, aggressive: bool = True) -> str:
        """
        Clean text with improved handling for different content types.
        """
        if not text or not isinstance(text, str):
            return ""
        
        # Basic cleanup
        text = text.strip()
        
        # Remove excessive whitespace and normalize line breaks
        text = re.sub(r'\r\n|\r|\n', '\n', text)
        text = re.sub(r'\n\s*\n\s*\n+', '\n\n', text)  # Multiple line breaks to double
        text = re.sub(r'[ \t]+', ' ', text)  # Multiple spaces/tabs to single space
        
        if aggressive:
            # Remove special characters but preserve basic punctuation
            text = re.sub(r'[^\w\s\.\!\?\,\;\:\-\(\)\[\]\"\'\n]', '', text)
            
            # Clean up excessive punctuation
            text = re.sub(r'\.{3,}', '...', text)  # Multiple dots to ellipsis
            text = re.sub(r'\.{2}', '.', text)     # Double dots to single
            text = re.sub(r'[\!\?]{2,}', lambda m: m.group()[0], text)  # Multiple !? to single
            
            # Remove standalone numbers and very short words in aggressive mode
            text = re.sub(r'\b\d+\b', '', text)
            text = re.sub(r'\b\w{1}\b', '', text)
        else:
            # Less aggressive - just clean up formatting
            text = re.sub(r'[^\w\s\.\!\?\,\;\:\-\(\)\[\]\"\'\n\&\%\$\@\#]', ' ', text)
        
        # Final cleanup
        text = re.sub(r'\s+', ' ', text)
        return text.strip()

    @lru_cache(maxsize=1000)
    def detect_language(self, text: str) -> Optional[str]:
        """
        Enhanced language detection with better fallbacks.
        """
        if not text or len(text.strip()) < 10:
            return None
        
        # First try langdetect if available
        try:
            from langdetect import detect
            lang = detect(self.clean_text(text, aggressive=False))
            return lang if lang in ['fr', 'en'] else 'fr'  # Default to French if unknown
        except Exception:
            pass
        
        # Fallback to word-based detection
        words = text.lower().split()
        french_indicators = 0
        english_indicators = 0
        
        # Count stop words
        for word in words[:100]:  # Check first 100 words for efficiency
            cleaned_word = re.sub(r'[^\w]', '', word)
            if cleaned_word in self.stop_words_fr:
                french_indicators += 1
            if cleaned_word in self.stop_words_en:
                english_indicators += 1
        
        # Check for specific language patterns
        french_patterns = [r'\bque\b', r'\bune?\b', r'\bdu\b', r'\bdes\b', r'\baux?\b']
        english_patterns = [r'\bthe\b', r'\band\b', r'\bwith\b', r'\bthat\b']
        
        for pattern in french_patterns:
            french_indicators += len(re.findall(pattern, text.lower()))
        
        for pattern in english_patterns:
            english_indicators += len(re.findall(pattern, text.lower()))
        
        if french_indicators > english_indicators:
            return 'fr'
        elif english_indicators > 0:
            return 'en'
        else:
            return 'fr'  # Default to French
    
    def tokenize_words(self, text: str, language: str = 'fr') -> List[str]:
        """
        Enhanced word tokenization with better handling of special characters.
        """
        if not text:
            return []
        
        clean_text = self.clean_text(text, aggressive=False)
        
        # Extract words including accented characters
        words = re.findall(r'\b[a-zA-ZÀ-ÿ]+\b', clean_text.lower())
        
        # Filter stop words and very short words
        stop_words = self.stop_words_fr if language == 'fr' else self.stop_words_en
        tokens = [word for word in words if word not in stop_words and len(word) >= 2]
        
        return tokens
    
    def tokenize_sentences(self, text: str, language: str = 'fr') -> List[str]:
        """
        Enhanced sentence tokenization with better handling of edge cases.
        """
        if not text:
            return []
        
        clean_text = self.clean_text(text, aggressive=False)
        
        # Split on sentence-ending punctuation but preserve abbreviations
        sentences = re.split(r'(?<=[.!?])\s+(?=[A-ZÀ-Ÿ])', clean_text)
        
        # Clean and filter sentences
        clean_sentences = []
        for sent in sentences:
            sent = sent.strip()
            if sent and len(sent) > 10:  # Minimum sentence length
                # Remove sentences that are mostly numbers or special chars
                if len(re.findall(r'[a-zA-ZÀ-ÿ]', sent)) >= len(sent) * 0.5:
                    clean_sentences.append(sent)
        
        return clean_sentences
    
    def extract_keywords(self, text: str, max_keywords: int = 10) -> List[str]:
        """
        Improved keyword extraction with TF-IDF-like scoring.
        """
        if not text:
            return []
        
        language = self.detect_language(text) or 'fr'
        words = self.tokenize_words(text, language)
        
        if not words:
            return []
        
        # Count word frequencies
        word_freq = {}
        for word in words:
            if len(word) >= 3:  # Only consider words with 3+ characters
                word_freq[word] = word_freq.get(word, 0) + 1
        
        # Simple TF scoring (more frequent words get higher scores)
        total_words = len(words)
        word_scores = {}
        
        for word, freq in word_freq.items():
            # TF score
            tf = freq / total_words
            # Boost score for longer words (they're often more meaningful)
            length_boost = min(len(word) / 10.0, 1.5)
            word_scores[word] = tf * length_boost
        
        # Sort by score and return top keywords
        sorted_words = sorted(word_scores.items(), key=lambda x: x[1], reverse=True)
        return [word for word, score in sorted_words[:max_keywords]]
    
    def chunk_text(self, text: str, chunk_size: int = 800, overlap: int = 100) -> List[str]:
        """
        Enhanced text chunking with better sentence boundary preservation.
        """
        if not text:
            return []
        
        text = text.strip()
        if len(text) <= chunk_size:
            return [text] if text else []
        
        chunks = []
        sentences = self.tokenize_sentences(text)
        
        if not sentences:
            # Fallback to word-based chunking if sentence tokenization fails
            return self._chunk_by_words(text, chunk_size, overlap)
        
        current_chunk = ""
        
        for sentence in sentences:
            # If adding this sentence would exceed chunk_size
            if len(current_chunk) + len(sentence) + 1 > chunk_size:
                if current_chunk:
                    chunks.append(current_chunk.strip())
                    
                    # Handle overlap
                    if overlap > 0 and len(current_chunk) > overlap:
                        # Take last 'overlap' characters as start of next chunk
                        overlap_text = current_chunk[-overlap:].strip()
                        # Find the start of the last complete word in overlap
                        last_space = overlap_text.rfind(' ')
                        if last_space > 0:
                            overlap_text = overlap_text[last_space:].strip()
                        current_chunk = overlap_text + " " + sentence if overlap_text else sentence
                    else:
                        current_chunk = sentence
                else:
                    # Single sentence is longer than chunk_size
                    if len(sentence) > chunk_size:
                        # Split long sentence by words
                        sub_chunks = self._chunk_by_words(sentence, chunk_size, overlap)
                        chunks.extend(sub_chunks)
                        current_chunk = ""
                    else:
                        current_chunk = sentence
            else:
                current_chunk += " " + sentence if current_chunk else sentence
        
        # Add the last chunk
        if current_chunk and current_chunk.strip():
            chunks.append(current_chunk.strip())
        
        # Filter out empty chunks and very small chunks
        return [chunk for chunk in chunks if chunk and len(chunk.strip()) >= 20]
    
    def _chunk_by_words(self, text: str, chunk_size: int, overlap: int) -> List[str]:
        """
        Fallback word-based chunking when sentence chunking fails.
        """
        words = text.split()
        if not words:
            return []
        
        chunks = []
        current_words = []
        current_length = 0
        
        for word in words:
            word_length = len(word) + 1  # +1 for space
            
            if current_length + word_length > chunk_size and current_words:
                # Create chunk from current words
                chunk_text = ' '.join(current_words)
                chunks.append(chunk_text)
                
                # Handle overlap
                if overlap > 0:
                    # Calculate how many words to keep for overlap
                    overlap_words = []
                    overlap_length = 0
                    
                    for w in reversed(current_words):
                        if overlap_length + len(w) + 1 <= overlap:
                            overlap_words.insert(0, w)
                            overlap_length += len(w) + 1
                        else:
                            break
                    
                    current_words = overlap_words + [word]
                    current_length = sum(len(w) + 1 for w in current_words) - 1
                else:
                    current_words = [word]
                    current_length = word_length - 1
            else:
                current_words.append(word)
                current_length += word_length
        
        # Add final chunk
        if current_words:
            chunks.append(' '.join(current_words))
        
        return chunks
    
    def get_text_stats(self, text: str) -> Dict[str, Any]:
        """
        Enhanced text statistics with more useful metrics.
        """
        if not text:
            return {
                'char_count': 0,
                'word_count': 0,
                'sentence_count': 0,
                'paragraph_count': 0,
                'language': None,
                'avg_word_length': 0,
                'avg_sentence_length': 0,
                'reading_time_minutes': 0,
                'complexity_score': 0
            }
        
        language = self.detect_language(text)
        words = self.tokenize_words(text, language or 'fr')
        sentences = self.tokenize_sentences(text, language or 'fr')
        paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]
        
        # Calculate reading time (average 200 words per minute)
        reading_time = max(1, len(words) / 200)
        
        # Simple complexity score based on average sentence length and word length
        avg_sentence_len = len(words) / len(sentences) if sentences else 0
        avg_word_len = sum(len(word) for word in words) / len(words) if words else 0
        complexity = min(10, (avg_sentence_len / 15) * 5 + (avg_word_len / 6) * 5)
        
        return {
            'char_count': len(text),
            'word_count': len(words),
            'sentence_count': len(sentences),
            'paragraph_count': len(paragraphs),
            'language': language,
            'avg_word_length': round(avg_word_len, 2),
            'avg_sentence_length': round(avg_sentence_len, 2),
            'reading_time_minutes': round(reading_time, 1),
            'complexity_score': round(complexity, 1)
        }
    
    def preprocess_for_embedding(self, text: str) -> str:
        """
        Enhanced preprocessing specifically optimized for embedding generation.
        """
        if not text:
            return ""
        
        # Clean text but preserve more structure for embeddings
        text = self.clean_text(text, aggressive=False)
        language = self.detect_language(text) or 'fr'
        
        # Normalize whitespace but preserve paragraph breaks
        text = re.sub(r'[ \t]+', ' ', text)
        text = re.sub(r'\n\s*\n+', '\n\n', text)
        
        # Replace numbers with token (helps with generalization)
        text = re.sub(r'\b\d+(?:\.\d+)?\b', '[NUM]', text)
        
        # Normalize common punctuation
        # text = re.sub(r'["""]', '"', text)
        # text = re.sub(r'[''']', "'", text)
        # text = re.sub(r'[–—]', '-', text)
        
        # Remove excessive punctuation but keep sentence structure
        text = re.sub(r'([.!?]){2,}', r'\1', text)
        
        return text.strip()
    
    def extract_entities_simple(self, text: str) -> List[Dict[str, Any]]:
        """
        Enhanced simple entity extraction with more patterns.
        """
        if not text:
            return []
        
        entities = []
        
        # Email addresses
        email_pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
        emails = re.findall(email_pattern, text)
        for email in emails:
            entities.append({
                'text': email,
                'label': 'EMAIL',
                'confidence': 0.9,
                'start': text.find(email),
                'end': text.find(email) + len(email)
            })
        
        # Phone numbers (French format)
        phone_patterns = [
            r'\b(?:\+33|0)[1-9](?:[0-9]{8})\b',  # French format
            r'\b\d{2}[.\-\s]?\d{2}[.\-\s]?\d{2}[.\-\s]?\d{2}[.\-\s]?\d{2}\b',  # General format
        ]
        
        for pattern in phone_patterns:
            phones = re.findall(pattern, text)
            for phone in phones:
                entities.append({
                    'text': phone,
                    'label': 'PHONE',
                    'confidence': 0.8,
                    'start': text.find(phone),
                    'end': text.find(phone) + len(phone)
                })
        
        # URLs
        url_pattern = r'https?://[^\s<>"{}|\\^`\[\]]+'
        urls = re.findall(url_pattern, text)
        for url in urls:
            entities.append({
                'text': url,
                'label': 'URL',
                'confidence': 0.9,
                'start': text.find(url),
                'end': text.find(url) + len(url)
            })
        
        # Dates (basic patterns)
        date_patterns = [
            r'\b\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4}\b',  # DD/MM/YYYY
            r'\b\d{4}[/\-\.]\d{1,2}[/\-\.]\d{1,2}\b',  # YYYY/MM/DD
        ]
        
        for pattern in date_patterns:
            dates = re.findall(pattern, text)
            for date in dates:
                entities.append({
                    'text': date,
                    'label': 'DATE',
                    'confidence': 0.7,
                    'start': text.find(date),
                    'end': text.find(date) + len(date)
                })
        
        # Currency amounts
        currency_pattern = r'\b\d+[.,]?\d*\s*(?:€|EUR|dollars?|\$|USD)\b'
        currencies = re.findall(currency_pattern, text, re.IGNORECASE)
        for currency in currencies:
            entities.append({
                'text': currency,
                'label': 'CURRENCY',
                'confidence': 0.8,
                'start': text.find(currency),
                'end': text.find(currency) + len(currency)
            })
        
        return entities
    
    def similarity_score(self, text1: str, text2: str) -> float:
        """
        Enhanced similarity scoring with multiple methods.
        """
        if not text1 or not text2:
            return 0.0
        
        # Method 1: Word overlap (Jaccard similarity)
        words1 = set(self.tokenize_words(text1))
        words2 = set(self.tokenize_words(text2))
        
        if not words1 or not words2:
            return 0.0
        
        intersection = len(words1.intersection(words2))
        union = len(words1.union(words2))
        jaccard = intersection / union if union > 0 else 0.0
        
        # Method 2: Character-level similarity
        chars1 = set(text1.lower())
        chars2 = set(text2.lower())
        char_intersection = len(chars1.intersection(chars2))
        char_union = len(chars1.union(chars2))
        char_sim = char_intersection / char_union if char_union > 0 else 0.0
        
        # Method 3: Length similarity
        len1, len2 = len(text1), len(text2)
        length_sim = min(len1, len2) / max(len1, len2) if max(len1, len2) > 0 else 0.0
        
        # Weighted combination
        return (jaccard * 0.6 + char_sim * 0.3 + length_sim * 0.1)
    
    def extract_summary(self, text: str, max_sentences: int = 3) -> str:
        """
        Enhanced text summarization using improved sentence scoring.
        """
        if not text:
            return ""
        
        sentences = self.tokenize_sentences(text)
        
        if len(sentences) <= max_sentences:
            return text
        
        # Calculate word frequencies
        words = self.tokenize_words(text)
        word_freq = {}
        for word in words:
            word_freq[word] = word_freq.get(word, 0) + 1
        
        # Score sentences
        sentence_scores = {}
        for i, sentence in enumerate(sentences):
            sentence_words = self.tokenize_words(sentence)
            
            if not sentence_words:
                sentence_scores[i] = 0
                continue
            
            # Base score: sum of word frequencies
            word_score = sum(word_freq.get(word, 0) for word in sentence_words)
            
            # Position bonus (first and last sentences are often important)
            position_bonus = 1.0
            if i == 0:  # First sentence
                position_bonus = 1.3
            elif i == len(sentences) - 1:  # Last sentence
                position_bonus = 1.1
            elif i < len(sentences) * 0.3:  # Early sentences
                position_bonus = 1.2
            
            # Length penalty (very short or very long sentences are less preferred)
            length_penalty = 1.0
            sent_len = len(sentence)
            if sent_len < 50 or sent_len > 200:
                length_penalty = 0.8
            
            # Question/exclamation bonus
            content_bonus = 1.0
            if sentence.strip().endswith(('?', '!')):
                content_bonus = 1.1
            
            final_score = (word_score / len(sentence_words)) * position_bonus * length_penalty * content_bonus
            sentence_scores[i] = final_score
        
        # Select top sentences and maintain order
        top_sentences = sorted(sentence_scores.items(), key=lambda x: x[1], reverse=True)[:max_sentences]
        top_sentences.sort(key=lambda x: x[0])  # Sort by original position
        
        summary_sentences = [sentences[i] for i, _ in top_sentences]
        return ' '.join(summary_sentences)
    
    def validate_text_quality(self, text: str) -> Dict[str, Any]:
        """
        Validate text quality and provide quality metrics.
        """
        if not text:
            return {
                'is_valid': False,
                'score': 0,
                'issues': ['Empty text'],
                'recommendations': ['Provide non-empty text']
            }
        
        issues = []
        recommendations = []
        score = 100  # Start with perfect score and deduct points
        
        # Check minimum length
        if len(text.strip()) < 20:
            issues.append('Text too short')
            recommendations.append('Provide longer text for better processing')
            score -= 30
        
        # Check for excessive repetition
        words = text.split()
        if len(words) > 10:
            unique_words = len(set(words))
            repetition_ratio = unique_words / len(words)
            if repetition_ratio < 0.3:
                issues.append('High word repetition')
                recommendations.append('Reduce repetitive content')
                score -= 20
        
        # Check character diversity
        unique_chars = len(set(text.lower().replace(' ', '')))
        if unique_chars < 10:
            issues.append('Low character diversity')
            recommendations.append('Ensure varied content')
            score -= 15
        
        # Check for balanced punctuation
        sentences = self.tokenize_sentences(text)
        if len(sentences) == 0 and len(text) > 100:
            issues.append('No clear sentence structure')
            recommendations.append('Add proper punctuation')
            score -= 25
        
        # Check language consistency
        detected_lang = self.detect_language(text)
        if not detected_lang:
            issues.append('Unable to detect language')
            recommendations.append('Use more standard vocabulary')
            score -= 10
        
        score = max(0, score)  # Ensure score doesn't go below 0
        
        return {
            'is_valid': score >= 50,
            'score': score,
            'quality_level': 'High' if score >= 80 else 'Medium' if score >= 50 else 'Low',
            'detected_language': detected_lang,
            'issues': issues,
            'recommendations': recommendations,
            'stats': self.get_text_stats(text)
        }


# Global instance and convenience functions
_text_processor = None

def get_text_processor() -> TextProcessor:
    global _text_processor
    if _text_processor is None:
        _text_processor = TextProcessor()
    return _text_processor

def clean_text(text: str, aggressive: bool = True) -> str:
    return get_text_processor().clean_text(text, aggressive)

def detect_language(text: str) -> Optional[str]:
    return get_text_processor().detect_language(text)

def tokenize_for_embedding(text: str) -> List[str]:
    processor = get_text_processor()
    language = processor.detect_language(text) or 'fr'
    return processor.tokenize_words(text, language)

def chunk_text(text: str, chunk_size: int = 512, overlap: int = 50) -> List[str]:
    return get_text_processor().chunk_text(text, chunk_size, overlap)

def preprocess_for_embedding(text: str) -> str:
    return get_text_processor().preprocess_for_embedding(text)

def extract_keywords(text: str, max_keywords: int = 10) -> List[str]:
    return get_text_processor().extract_keywords(text, max_keywords)

def get_text_stats(text: str) -> Dict[str, Any]:
    return get_text_processor().get_text_stats(text)

def extract_text_from_file(file_path: str) -> str:
    """
    Convenience function to extract text from files.
    This function is expected by the chat endpoint.
    """
    try:
        from utils.file_utils import FileExtractor
        return FileExtractor.extract_content(file_path)
    except Exception as e:
        logger.error(f"Error extracting text from {file_path}: {e}")
        return ""

def validate_text_quality(text: str) -> Dict[str, Any]:
    return get_text_processor().validate_text_quality(text)
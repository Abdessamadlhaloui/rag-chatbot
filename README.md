# RAG Chatbot - Intelligent Conversational Platform

[![Python](https://img.shields.io/badge/Python-3.8%2B-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104%2B-green.svg)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18%2B-blue.svg)](https://reactjs.org)
[![TypeScript](https://img.shields.io/badge/TypeScript-5%2B-blue.svg)](https://typescriptlang.org)
[![Docker](https://img.shields.io/badge/Docker-Ready-blue.svg)](https://docker.com)

A modern, intelligent chatbot platform built with Retrieval-Augmented Generation (RAG) architecture, combining semantic search with large language models to provide accurate, contextual responses based on your documents.

## 🎯 Features

### 🔍 **Advanced RAG Pipeline**
- **Multi-format document ingestion** (PDF, DOCX, TXT)
- **Semantic search** with ChromaDB vector database
- **Hybrid retrieval** combining BM25 and semantic search
- **Intelligent chunking** with context preservation
- **Source attribution** for transparency and verification

### 💬 **Conversational Interface**
- Real-time chat with WebSocket support
- Conversation history and session management
- Markdown rendering for rich responses
- Mobile-responsive design with Tailwind CSS

### 🔐 **Security & Authentication**
- JWT-based authentication system
- Role-based access control (RBAC)
- PostgreSQL for user management
- Secure password hashing with bcrypt

### 📊 **Document Management**
- Drag-and-drop file upload interface
- Document metadata management
- Automatic content extraction and processing
- Version control and document organization

### 🔧 **Admin Dashboard**
- User management interface
- System configuration and monitoring
- Document collection management
- Performance metrics and analytics

## 🏗️ Architecture

The platform follows a modern 3-tier architecture:

```
┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐
│   Frontend      │    │    Backend      │    │   Data Layer    │
│   (React/TS)    │◄──►│   (FastAPI)     │◄──►│ PostgreSQL +    │
│                 │    │                 │    │   ChromaDB      │
└─────────────────┘    └─────────────────┘    └─────────────────┘
```

### Backend Services
- **Authentication Service**: JWT tokens, user management
- **Document Service**: File processing, metadata extraction
- **RAG Service**: Semantic search, response generation
- **Chat Service**: Conversation management, WebSocket handling

### Frontend Components
- **ChatInterface**: Real-time conversation UI
- **DocumentUploader**: File management interface
- **UserProfile**: Account settings and preferences
- **AdminDashboard**: System administration

## 🚀 Quick Start

### Prerequisites
- Python 3.8+
- Node.js 16+
- PostgreSQL 12+
- Docker (optional)

### 1. Clone the Repository
```bash
git clone https://github.com/Abdessamadlhaloui/rag-chatbot.git
cd rag-chatbot
```

### 2. Backend Setup

```bash
cd backend

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Set up environment variables
cp .env.example .env
# Edit .env with your configuration

# Initialize database
alembic upgrade head

# Start the backend server
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### 3. Frontend Setup

```bash
cd frontend

# Install dependencies
npm install

# Set up environment variables
cp .env.example .env.local
# Edit .env.local with your configuration

# Start the development server
npm run dev
```

### 4. Access the Application
- **Frontend**: http://localhost:5173
- **Backend API**: http://localhost:8000
- **API Documentation**: http://localhost:8000/docs

## 🐳 Docker Deployment

### Using Docker Compose
```bash
# Build and start all services
docker-compose up -d

# View logs
docker-compose logs -f

# Stop services
docker-compose down
```

### Individual Services
```bash
# Backend only
docker build -t rag-backend ./backend
docker run -p 8000:8000 rag-backend

# Frontend only
docker build -t rag-frontend ./frontend
docker run -p 3000:3000 rag-frontend
```

## 📁 Project Structure

```
rag-chatbot/
├── backend/
│   ├── api/                    # API endpoints
│   │   └── v1/
│   │       ├── auth.py        # Authentication routes
│   │       ├── chat.py        # Chat endpoints
│   │       ├── documents.py   # Document management
│   │       └── users.py       # User management
│   ├── core/
│   │   ├── config.py          # Application configuration
│   │   ├── database.py        # Database connection
│   │   └── security.py        # Security utilities
│   ├── services/
│   │   ├── auth_service.py    # Authentication logic
│   │   ├── rag_service.py     # RAG implementation
│   │   ├── embedding_service.py # Embedding generation
│   │   └── chat_service.py    # Chat management
│   ├── models/                # Database models
│   ├── utils/                 # Utility functions
│   ├── main.py               # FastAPI application
│   └── requirements.txt      # Python dependencies
├── frontend/
│   ├── src/
│   │   ├── components/       # React components
│   │   ├── pages/           # Application pages
│   │   ├── hooks/           # Custom React hooks
│   │   ├── services/        # API services
│   │   ├── types/           # TypeScript definitions
│   │   └── utils/           # Utility functions
│   ├── public/              # Static assets
│   ├── package.json         # Node.js dependencies
│   └── vite.config.ts       # Vite configuration
├── docker-compose.yml       # Docker orchestration
├── .gitignore              # Git ignore rules
└── README.md               # This file
```

## 🔧 Configuration

### Backend Environment Variables
```env
# Database
DATABASE_URL=postgresql://user:password@localhost:5432/ragchat
POSTGRES_DB=ragchat
POSTGRES_USER=raguser
POSTGRES_PASSWORD=ragpassword

# Security
SECRET_KEY=your-secret-key-here
ACCESS_TOKEN_EXPIRE_MINUTES=30

# AI Services
HUGGINGFACE_API_KEY=your-huggingface-api-key
OPENAI_API_KEY=your-openai-api-key  # Optional

# Application
DEBUG=True
HOST=0.0.0.0
PORT=8000
```

### Frontend Environment Variables
```env
VITE_API_URL=http://localhost:8000/api/v1
VITE_USE_BACKEND_PROXY=true
VITE_DEV_PORT=5173
```

## 📖 API Documentation

The API documentation is automatically generated and available at:
- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc

### Key Endpoints
- `POST /auth/register` - User registration
- `POST /auth/login` - User authentication
- `POST /documents/upload` - Upload documents
- `POST /chat/send` - Send chat message
- `GET /chat/history` - Get conversation history
- `WebSocket /ws/chat/{connection_id}` - Real-time chat

## 🧪 Testing

### Backend Tests
```bash
cd backend
pytest tests/ -v --cov=.
```

### Frontend Tests
```bash
cd frontend
npm run test
npm run test:coverage
```

### Integration Tests
```bash
# Run end-to-end tests
npm run test:e2e
```

## 📊 Performance

### Benchmarks
- **Document Processing**: ~2-5 seconds per PDF
- **Query Response Time**: <50 seconds for 10 documents
- **Concurrent Users**: Up to 50 simultaneous connections
- **Vector Search**: Sub-second retrieval for 100k embeddings

### Optimization Features
- Embedding caching with Redis
- Async document processing
- Connection pooling for databases
- Lazy loading for UI components


### Development Workflow
1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Make your changes
4. Add tests for new functionality
5. Commit your changes (`git commit -m 'Add amazing feature'`)
6. Push to the branch (`git push origin feature/amazing-feature`)
7. Open a Pull Request


## 👥 Authors

- **Abdessamad Lahlaoui** - *Lead Developer* - [@Abdessamadlhaloui](https://github.com/Abdessamadlhaloui)

## 📞 Support

- **Documentation**: [Project Wiki](https://github.com/Abdessamadlhaloui/rag-chatbot/wiki)

## 🗺️ Roadmap

### Upcoming Features
- [ ] Multi-language support
- [ ] Knowledge graph integration
- [ ] Advanced analytics dashboard
- [ ] Mobile application
- [ ] Enterprise SSO integration
- [ ] Custom model fine-tuning
- [ ] API rate limiting
- [ ] Automated testing pipeline

 

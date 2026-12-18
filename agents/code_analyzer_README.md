## AI-Powered Legacy Code Understanding Assistant
### Project Overview
An agentic AI-powered platform that helps application maintenance engineers understand, analyze and investigate legacy application code using natural-language conversations.

The application integrates with Git repositories, performs language-specific static analysis, builds searchable code intelligence and uses specialized AI agents to generate evidence-backed explanations.

### Supported Languages – Prototype
COBOL
PL/SQL
Java

### Core Capabilities
Git repository integration (read-only).
Repository, branch and module selection.
Automated source code ingestion.
Legacy code structure analysis.
Business logic explanation.
Control-flow analysis.
Dependency identification.
Conversational code understanding.
Retrieval-augmented generation (RAG).
Multi-agent orchestration.
Evidence-backed confidence scores.
User feedback.
Authentication and role-based access control.

### Technology Baseline

Component	Technology
Frontend	React / Next.js
Backend	Python / FastAPI
Agent orchestration	LangGraph
Relational database	PostgreSQL
Vector search	pgvector
Code parsing	Tree-sitter and language-specific adapters
Cache	Redis
Background jobs	Celery
Authentication	OAuth2 / OIDC
Deployment	Docker
Monitoring	OpenTelemetry-compatible tooling
Technology choices are proposed defaults and must be confirmed against client infrastructure and security requirements.

### Documentation
Read these documents in order:

MASTER_SPECIFICATION.md
SYSTEM_ARCHITECTURE.md
AGENT_DESIGN.md
DATABASE_DESIGN.md
API_SPECIFICATION.md
SECURITY_AND_PRIVACY.md
IMPLEMENTATION_BACKLOG.md
TEST_STRATEGY.md
DEPLOYMENT_GUIDE.md
DECISIONS_AND_ASSUMPTIONS.md

### Project Structure

text
legacy-code-assistant/
├── frontend/
├── backend/
│   ├── api/
│   ├── agents/
│   ├── ingestion/
│   ├── parsers/
│   ├── intelligence/
│   ├── security/
│   ├── database/
│   └── workers/
├── tests/
├── sample_data/
│   ├── cobol/
│   ├── plsql/
│   └── java/
├── infrastructure/
├── docs/
├── docker-compose.yml
├── README.md
└── .env.example

### Development Principles
Source repositories must remain read-only.
All AI responses must be grounded in retrieved source evidence.
All answers must preserve repository and commit context.
Agents must operate through controlled tools.
Backend authorization is mandatory.
Uncertain conclusions must be explicitly identified.
Code analysis must combine static analysis and LLM reasoning.
Every major capability must have automated tests.

### Development Startup
The initial development environment should provide:

PostgreSQL with pgvector.
Redis.
FastAPI backend.
React frontend.
Background worker.
Configured LLM provider.
Configured Git provider.
Synthetic legacy source code.
See DEPLOYMENT_GUIDE.md for the proposed environment setup.

### Definition of Done
The application must demonstrate authorized Git access, analysis of all three prototype languages, source-grounded explanations, dependency identification, conversational interactions, confidence assessments and feedback capture without modifying repository contents.
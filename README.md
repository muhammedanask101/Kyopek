# Kyopek — Agentic Conversational Commerce System

**A stateful, tool-using AI agent for multi-step commercial workflows.**

Kyopek is a Python-based agentic backend designed to manage conversational business interactions through WhatsApp. Rather than treating every message as an isolated question, it maintains conversational and workflow context, interprets user intent, plans actions, executes business tools, evaluates outcomes, and persists state across interactions.

The central engineering challenge is turning natural-language conversations into reliable business operations.

A customer might negotiate a price, request a change to an agreement, ask for clarification, or confirm a deal across several messages. Kyopek is designed to coordinate these interactions through a persistent agent runtime instead of relying exclusively on fixed conversational scripts.

---

## The Problem

Traditional chatbots are usually optimized for answering individual messages. Real business workflows are more complicated:

- A conversation can span multiple sessions.
- The user's intent may change as negotiations progress.
- Important details may be distributed across several messages.
- Actions can depend on previous decisions and approvals.
- A tool can fail or return an unexpected result.
- The system must distinguish between understanding a request and being authorized to execute it.

Kyopek explores a hybrid agent architecture that combines LLM-based planning with deterministic validation, structured state, and controlled tool execution.

## Core Capabilities

### 1. Multi-step agent execution
- Iterative planning and execution through a bounded agent loop.
- Tool selection based on the current workflow and available context.
- Tool observations are incorporated into subsequent decisions.
- Goal and workflow state are updated as execution progresses.

### 2. Persistent conversational memory
- Conversation history and summaries.
- Customer and business context.
- Persistent workflow and agreement state.
- Semantic memory retrieval.
- Recent events and feedback signals.

### 3. Structured commercial workflows
- Agreement draft creation.
- Contractor approval workflows.
- Negotiation event recording.
- Agreement term updates.
- Agreement confirmation and finalization.
- Change orders and follow-up scheduling.

### 4. Hybrid decision-making
- Message and intent analysis.
- Confidence and uncertainty estimation.
- Deterministic routing for suitable high-confidence cases.
- LLM-based planning for more complex decisions.
- Cost-tier selection for model calls.

### 5. Validation and recoverability
- Structured validation of tool arguments using Pydantic.
- Guardrails around sensitive agreement actions.
- Bounded execution to prevent uncontrolled agent loops.
- Tool failure observations and recovery-oriented reflection.

### 6. Observability and feedback
- Agent execution traces.
- Run-level metrics.
- Tool outcome tracking.
- Feedback signals and learning profiles.

---

## Architecture

Kyopek uses a modular hybrid-agent architecture.

```mermaid
flowchart TD
    A[Incoming WhatsApp Message] --> B[Agent Controller]
    B --> C[Context and Memory Assembly]
    C --> D[Message and Policy Analysis]
    D --> E[Goal and Strategy Construction]
    E --> F[Agent Planning Loop]

    F --> G[Planner]
    G --> H{Next Action}
    H -->|Respond| I[Response Composition]
    H -->|Execute Tool| J[Action Validation]
    J --> K[Tool Execution]
    K --> L[Tool Observation]
    L --> M[Reflection and State Update]
    M --> F

    I --> N[Persist Conversation and State]
    N --> O[Metrics, Learning and Traces]
```

### Agent runtime

The main runtime is implemented in `app/services/agent/`.

| Component | Responsibility |
|---|---|
| `controller.py` | Coordinates incoming messages, context assembly, agent execution, and persistence. |
| `main_agent.py` | Executes the bounded multi-step agent loop. |
| `planner.py` | Selects the next action using workflow context, ranked tools, and LLM planning. |
| `policy.py` | Analyzes intent, uncertainty, complexity, and model-cost tier. |
| `tools.py` | Provides the agent's tool registry, ranking, and execution handlers. |
| `validator.py` | Validates structured arguments before sensitive actions execute. |
| `memory.py` | Builds memory context and persists conversation and workflow state. |
| `reflection.py` | Evaluates tool outcomes and produces execution feedback. |
| `learning.py` | Records behavioral signals and updates learning profiles. |
| `deal_state.py` | Models the current state of a commercial agreement. |

### The execution cycle

For a typical incoming message, the runtime follows this process:

1. **Context assembly:** Retrieve relevant conversation history, persistent state, business context, and memory.
2. **Analysis:** Identify likely intent, workflow phase, message signals, and uncertainty.
3. **Planning:** Determine the next action using the current goal, available tools, and LLM reasoning where appropriate.
4. **Validation:** Validate the proposed action and its arguments.
5. **Execution:** Invoke the corresponding business tool.
6. **Observation:** Capture the tool result, including success or failure.
7. **Reflection:** Evaluate the result and update the working state.
8. **Persistence:** Store the updated conversation, state, and relevant learning signals.

The agent loop is bounded to a maximum of six steps per run.

---

## Technology Stack

| Area | Technologies |
|---|---|
| Language | Python |
| Backend API | FastAPI |
| Data validation | Pydantic |
| Database | MongoDB |
| LLM integration | OpenAI and Google Gemini configuration |
| Messaging interface | WhatsApp Business Cloud API |
| Rate limiting | SlowAPI |
| Server | Uvicorn |
| Configuration | Environment variables and python-dotenv |

The backend is organized into separate API, routing, database, service, and agent layers.

---

## Project Structure

```text
Kyopek/
├── app/
│   ├── api/                 # API contracts and response utilities
│   ├── core/                # Application configuration
│   ├── db/                  # Database initialization and access
│   ├── models/              # Data models
│   ├── routes/              # HTTP and webhook routes
│   ├── services/
│   │   ├── agent/           # Agent runtime and decision-making
│   │   ├── intelligence/    # Supporting business intelligence
│   │   └── ...              # Supporting application services
│   └── main.py              # FastAPI application entry point
├── dashboard/               # Dashboard application
├── .env.example             # Environment configuration template
└── requirements.txt         # Python dependencies
```

---

## Getting Started

### Prerequisites

- Python 3.10 or later
- MongoDB instance
- OpenAI or Google Gemini API credentials
- WhatsApp Business Cloud API credentials for live messaging integration

### 1. Clone the repository

```bash
git clone https://github.com/muhammedanask101/Kyopek.git
cd Kyopek
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

Create a `.env` file using the provided template:

```bash
cp .env.example .env
```

Configure the required credentials and settings, including:

- `OPENAI_API_KEY`
- `GEMINI_API_KEY`
- `LLM_PROVIDER`
- `MONGODB_URI`
- `MONGODB_DB_NAME`
- WhatsApp Business API credentials
- Manager authentication settings

Use placeholder values for credentials that are not required by your chosen development configuration. Never commit real secrets.

### 4. Start the backend

```bash
uvicorn app.main:app --reload
```

### 5. Verify the application

Visit:

```text
http://127.0.0.1:8000/health
```

FastAPI's interactive API documentation is available at:

```text
http://127.0.0.1:8000/docs
```

> **Note:** Running the backend is not the same as completing a live WhatsApp integration. Live messaging requires valid provider credentials and webhook configuration.

---

## Engineering Design Decisions

### Why a hybrid agent?

Unrestricted LLM execution is difficult to make reliable for workflows involving commercial agreements and consequential actions.

Kyopek therefore separates flexible reasoning from deterministic execution controls.

The LLM can help decide what should happen next, while structured validation and application logic constrain what the system can execute.

### Why persistent state?

A multi-step commercial workflow cannot be reliably represented by the latest message alone.

Kyopek maintains workflow state, agreement context, conversation history, and retrieved memory so that subsequent decisions can take previous interactions into account.

### Why a bounded execution loop?

An agent should not be allowed to execute indefinitely. Kyopek limits the number of steps in an individual run and records tool observations and execution outcomes.

### Why modular architecture?

Separating planning, policy, memory, validation, tools, and reflection makes the agent easier to inspect, debug, test, and extend.

---

## Current Development Focus

Kyopek is an evolving engineering project. Areas of continued development include:

- Improving planning reliability and action selection.
- Strengthening tool execution and failure recovery.
- Improving memory relevance and retrieval quality.
- Building systematic agent evaluation and regression testing.
- Measuring latency, token usage, and execution cost.
- Expanding observability and workflow-level metrics.

The goal is to move beyond a conversational interface toward a more reliable, measurable, and extensible agent system.

---

## Repository

**GitHub:** https://github.com/muhammedanask101/Kyopek

**Primary implementation:** `app/services/agent/`


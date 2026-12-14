# Orchestrator Specification

## 1. Purpose

Build a supervisor-orchestrated, multi-agent application that:

- Accepts a user goal through a chat interface or API.
- Converts the goal into an explicit plan.
- Discovers specialist agents at runtime over A2A.
- Delegates each applicable step to the appropriate specialist.
- Combines specialist responses into one user-facing answer.
- Allows specialist agents to be developed, built, deployed, updated, or retired independently of the supervisor.

The system is an orchestrator for containerized applications. It is not a monolithic implementation of every specialist capability.

## 2. System Scope

### 2.1 Included

The system shall include:

1. A supervisor/orchestrator service.
2. A runtime A2A agent registry.
3. Dynamic delegation tools generated from the live registry.
4. Plan recording and delegation guardrails.
5. Session and conversation handling.
6. A chat API and browser chat interface.
7. Agent health and readiness behavior.
8. Agent onboarding, registration, refresh, removal, and liveness reporting.
9. Containerized supervisor and specialist agent builds.
10. Independent deployment of supervisor and specialist agent artifacts.
11. CI/CD integration points for supervisor and agent releases.
12. Trace and diagnostic output sufficient to show how a response was produced.

### 2.2 Explicitly excluded

The following are not functional requirements:

- Workstation or developer machine setup procedures.
- A specific local IDE or operating-system setup.
- Datacenter, cloud-account, network, DNS, identity, or Terraform resource provisioning.
- A mandatory registry database or service for the proof of concept.
- A mandatory authentication provider for the chat endpoint.
- A mandatory distributed tracing vendor or live external data source.
- Keeping infrastructure provisioning instructions inside the orchestrator requirement.

Infrastructure implementation details may be used for deployment, but the requirement is at the application and delivery level.

## 3. Architectural Requirements

### 3.1 Independent services

- The supervisor and every specialist agent shall be independently deployable containerized services.
- The supervisor shall contain no imports or direct code dependencies on specialist agent implementations.
- Specialist agents shall not depend on the supervisor implementation being part of their source process.
- A specialist agent shall be usable as an independent A2A service.
- Agents written in languages or frameworks other than Google ADK shall be supported when they expose a valid A2A agent card and A2A endpoint.

### 3.2 A2A contract

The agent card at `/.well-known/agent-card.json` is the public integration contract.

The card shall provide at minimum:

- Agent name.
- Agent description.
- Protocol/version information when available.
- A list of skills, each with a name and description.

The registry shall derive:

- The delegation tool name.
- The agent description presented to the supervisor.
- The available skills presented to the supervisor.
- The agent's reachable base URL.

The card is authoritative for routing and capability discovery. The supervisor shall not maintain a static import or registration list for agents.

### 3.3 Dynamic delegation

- Registered live agents shall be exposed to the supervisor as ordinary delegation tools.
- Delegation tools shall be rebuilt or refreshed when the registry changes.
- A newly registered agent shall be available to the supervisor on a subsequent request without supervisor restart or redeploy.
- An agent-card change shall update the agent's routing description or skills on the next refresh.
- Removed or unreachable agents shall not remain in the live delegation tool set.
- Every delegated request shall contain all facts needed by the specialist. The specialist shall receive no hidden conversation history or shared session state.

### 3.4 Generic onboarding

The system shall provide a generic agent server/kit or equivalent that can:

- Serve an ADK agent over A2A.
- Publish an agent card.
- Expose liveness and readiness endpoints.
- Register with the supervisor.
- Repeat registration as a heartbeat.
- Operate from an independently built container image.

Adding a new agent shall require agent-specific implementation, its public URL, and a container image. It shall not require changing supervisor agent code.

## 4. Supervisor Requirements

### 4.1 Goal intake

The supervisor shall:

- Accept one user message per chat turn.
- Preserve conversation context when a session ID is supplied.
- Support an API client and browser client.
- Return a final human-readable answer.
- Avoid guessing when no suitable live specialist is available.
- State clearly if a requested capability is outside the available roster or could not be resolved.

### 4.2 Live roster instruction

Before each model request, the supervisor shall receive a fresh textual roster containing:

- Live agent tool names.
- Agent descriptions.
- Relevant skills.
- An indication that unreachable agents must not be called.

If no agent is live, the supervisor shall tell the user that no specialist is currently available rather than fabricating a result.

### 4.3 Planning

For each user turn, the supervisor shall define a plan consisting of:

- A single sentence describing the actual user goal.
- An ordered list of execution steps.
- The target agent tool name or `supervisor` for each step.
- The self-contained instruction to send to the target.

The plan shall be recorded before delegated execution begins.

The system shall expose the plan to the user through the API/UI as structured data:

- `goal`
- `steps`
- `step`
- `agent`
- `action`

A direct supervisor answer without delegation is allowed. In that case the plan may be `null`.

### 4.4 Delegation

Delegation calls shall use one plain-English `request` instruction that includes every fact required to complete the task.

The supervisor shall:

- Synthesize outputs from multiple specialists.
- Preserve relevant facts and units from specialist responses.
- Not expose specialist-internal tool arguments to the user as the plan or final answer.
- Return a clear error or partial answer if one specialist fails.
- Avoid claiming that an agent was called when no delegation reached it.

### 4.5 Guardrails

The supervisor shall enforce the following guardrails in executable code, not only in prompt text:

1. **Plan first**
   - Delegation before `record_plan` is called shall be refused.
   - The model shall be instructed to record a plan and retry unchanged.

2. **No repeated delegation**
   - An identical delegation to the same agent in the same turn shall return the prior answer rather than repeat the A2A call.
   - The response shall be marked as cached and the supervisor shall be told to use it or ask a materially different question.

3. **Delegation budget**
   - Each turn shall have a configurable maximum number of delegated agent calls.
   - When the limit is reached, additional delegations shall be refused.
   - The supervisor shall answer from available results and state any unresolved part.

4. **LLM call ceiling**
   - Each turn shall have a configurable maximum LLM-call count as a final loop-prevention mechanism.

The default values may be configurable, but defaults shall remain bounded so one turn cannot run indefinitely or without cost controls.

## 5. Registry Requirements

### 5.1 Registration

The registry shall support:

- Agent self-registration by base URL.
- Operator registration by base URL.
- Seed registration from configuration.
- Idempotent repeated registration as heartbeat behavior.
- Registration-token protection for write operations.
- Open or token-based read access as configured.

The registry shall fetch the agent card and reject:

- An unreachable base URL.
- A non-JSON response.
- A response that is not an agent card.
- A card with no name.
- Invalid or unsupported registration input.

### 5.2 Agent identity

The registry shall:

- Derive a stable, readable, identifier-safe tool name from the card name.
- Preserve registry identity across heartbeat calls.
- Supersede a stale entry if an agent changes name at the same URL.
- Remove duplicate entries for the same base URL.
- Preserve agent registration metadata needed for display and operation.

### 5.3 Liveness and refresh

The registry shall:

- Re-fetch cards periodically.
- Mark agents unreachable when a card cannot be obtained.
- Return them to live status when they become reachable again.
- Support manual refresh of all cards.
- Support configurable TTL and eviction of stale unreachable agents.
- Rebuild delegation tools when the live roster or a card changes.
- Preserve the last known error for diagnostics.

Heartbeats shall be independent of supervisor startup order. Starting or restarting the supervisor shall not prevent later agent registration.

### 5.4 Registry state

The proof-of-concept implementation may hold registry state in process memory.

It shall optionally support persistent roster mirroring so a restart can restore entries until liveness is rechecked.

Any persisted implementation shall preserve the distinction between `live` and `restored but not yet verified`.

## 6. Specialist Agent Requirements

### 6.1 Public agent behavior

Every specialist shall:

- Serve A2A.
- Publish `/.well-known/agent-card.json`.
- Expose liveness and readiness health endpoints.
- Provide a description that names both capability and exclusions.
- Implement tools with unambiguous names, type hints, and human-readable docstrings.
- Prefer tools over memory or model inference for factual operations.
- Return structured, human-readable errors.
- Declare data that is live, static, sampled, or indicative.
- Operate with no access to prior supervisor conversation history.

### 6.2 Tool return contract

Specialist tools should return:

- `status: "ok"` for success.
- `status: "error"` for a known tool failure.
- `error_message` for human-readable failure detail.

The response may include additional domain-specific fields.

### 6.3 Agent description quality

The card description is routing data. It shall:

- State the capabilities in words users might use.
- State what the agent explicitly does not do.
- Be concise enough to serve as a supervisor tool description.
- Avoid implementation-detail jargon unless it is the actual routing capability.

Tool descriptions used for routing shall avoid exposing internal function arguments. The supervisor shall be told to delegate with plain-English text.

## 7. Chat API Requirements

### 7.1 Chat endpoint

The system shall provide `POST /api/chat` with:

- `message`
- Optional `session_id`
- Optional `user_id`

The response shall include:

- `reply`
- `session_id`
- `tool_calls`
- `plan`
- `trace`

The system shall preserve context between turns when the supplied session is reused.

### 7.2 Validation

- Empty chat messages shall be rejected.
- Chat messages above the configured maximum length shall be rejected.
- User IDs shall be subject to a configured maximum length.
- Invalid registry URLs shall be rejected.

### 7.3 Registry endpoints

The system shall provide:

- `GET /api/registry/agents`
- `POST /api/registry/agents`
- `DELETE /api/registry/agents/{agent_name}`
- `POST /api/registry/refresh`

Registry read endpoints shall remain usable for chat/UI roster display.
Registry write endpoints shall enforce the shared registry token when configured.

### 7.4 Session endpoint

The system shall provide an endpoint or equivalent operation to reset a conversation session.

Resetting a session shall remove prior conversation context for that user/session pair.

### 7.5 Health endpoints

- `/healthz` shall report process liveness without invoking the model or an agent.
- `/readyz` shall report readiness to serve chat.
- Readiness shall not require at least one specialist agent. An empty roster is a valid ready state.
- Readiness shall report model configuration and registered/live agent counts.

### 7.6 HTTP behavior

The application shall use appropriate status codes for:

- Successful chat processing.
- Validation failures.
- Invalid or missing registry credentials.
- Unknown registry agents.
- Invalid agent registration.
- Supervisor/upstream failure.
- Service startup/readiness conditions.

The API shall expose interactive documentation for supported endpoints.

## 8. Trace and User Transparency

The system shall provide a delegation trace for each turn.

Each trace entry shall identify:

- Agent or internal tool name.
- Call kind: delegation or internal operation.
- Request sent to the agent.
- Status: `ok`, `cached`, `error`, or equivalent.
- Response or concise error summary.

Calls blocked by guardrails before reaching an agent shall not be represented as successful agent delegations.

The chat UI shall expose:

- The live agent roster.
- The recorded plan.
- The delegation trace.
- Session continuity.
- A reset-session action.

## 9. Session Requirements

- Each chat turn shall execute within a user/session context.
- Reusing a session ID shall preserve prior conversation context.
- A session without a supplied ID shall receive a generated ID.
- Reset shall delete session history.
- Session storage may be in-process for the proof of concept.
- Distributed or database-backed session storage shall be supported as an application configuration option.
- Replicated application instances shall not use in-memory session state as the sole production mechanism.

## 10. Containerized Development and Deployment

### 10.1 Container requirements

- The supervisor shall have a buildable container image containing the supervisor application and no specialist agent source.
- Each specialist shall have a container image containing only that agent and shared agent runtime support.
- One shared agent container build pattern shall support building multiple named agents.
- Images shall be platform-compatible with the target deployment environment.
- Container startup shall obtain external configuration from environment variables or equivalent runtime injection.
- Secrets shall be injected as secrets and shall not be committed in source files or normal configuration files.

### 10.2 Independent release lifecycle

The supervisor and agents shall have independent release lifecycles:

- Supervisors may be deployed without redeploying all agents.
- Each agent may be deployed without restarting or rebuilding the supervisor.
- A newly deployed agent shall register itself and appear in the supervisor roster.
- A redeployed agent with a changed card shall refresh the supervisor's delegation description and skills.
- An agent removal shall remove its container independently of other agents.

### 10.3 Deployment automation

The application shall support repeatable automated deployment of:

- The supervisor container.
- Any number of named specialist containers.
- Configured public/private image access.
- Agent-specific scaling and environment settings.

CI/CD shall support separate supervisor and agent pipelines.
Supervisor pipelines shall trigger for supervisor, orchestration, or shared supervisor dependency changes.
Agent pipelines shall trigger for that agent, its shared runtime, or relevant container dependencies.

### 10.4 Rollback

The deployed container platform shall support selecting or activating a prior release for the supervisor or an individual agent.
Rollback shall not require the removal or redeployment of unrelated agents.

### 10.5 Container behavior

The containerized application shall:

- Fail fast when mandatory model credentials are absent.
- Start with an empty agent roster without failing readiness.
- Retry transient self-registration failures.
- Use a reachability address for agents that is resolvable from the supervisor, not merely from a developer browser or agent container itself.
- Terminate cleanly and release A2A client resources.

## 11. Configuration Requirements

The application shall expose configuration through environment variables or an equivalent runtime configuration mechanism.

Required/meaningful supervisor settings include:

- Model provider/key configuration.
- Model name.
- Optional model API base.
- Supervisor instruction/prompt.
- Application name and port.
- Allowed origins.
- Log level.
- Session storage configuration.
- Registry token.
- Seed agent URLs.
- Registry refresh interval.
- Registry TTL.
- Card fetch timeout.
- Delegated-call timeout.
- Maximum delegations per turn.
- Maximum LLM calls per turn.

Agent settings include:

- Agent module.
- Public agent URL.
- Supervisor URL.
- Registry token.
- Heartbeat interval.
- Registration-required behavior.
- Container port.

Configuration shall preserve the same container image behavior across deployment environments.

## 12. Security Requirements

- Registry writes shall be protected by a shared secret when exposed beyond a trusted private network.
- Registry tokens shall be compared using constant-time comparison.
- Chat access may be protected by an external or platform identity mechanism.
- Agent access may be restricted by network boundary or private ingress.
- LLM credentials, registry tokens, and image-registry credentials shall not be source-controlled.
- Cross-service secret values shall be injected at deployment/runtime.
- CORS origins shall be configurable and restrictive in production.
- User input and agent responses shall be treated as untrusted content.
- Agent delegation shall not grant an agent authority beyond the capabilities implemented by its tools.
- An open registry shall be considered unsafe on a public endpoint.

## 13. Reliability and Operational Requirements

- A specialist outage shall not prevent the supervisor from serving chat or exposing the roster.
- Card refresh shall not be fatal to the supervisor process.
- Agent heartbeat failure shall leave the supervisor able to retry later.
- A model/upstream failure shall return a documented supervisor-turn error rather than an infinite retry loop.
- Registry refresh and A2A calls shall have bounded timeouts.
- Logs shall expose registration, refresh, routing, guardrail, and A2A failures.
- The system shall provide enough information to identify the agent called, request sent, status, and response in a turn trace.
- Operational limits shall avoid unbounded model calls or A2A calls.

The proof of concept may use in-memory registries and sessions, but the specification identifies external persistent storage and distributed registry/session implementations as production follow-up requirements.

## 14. Performance and Capacity

- Liveness checks shall not invoke an LLM or specialist agent.
- Readiness shall not require every specialist to be live.
- Registry card refresh shall run independently of chat request handling.
- Delegation tools shall reuse remote clients when agent cards are unchanged.
- The supervisor shall rebuild delegation tools only when the registry version changes.
- The system shall allow independent scaling of the supervisor and each agent.
- Capacity and cost limits shall be configurable.

## 15. Browser and User Experience Requirements

The browser application shall:

- Submit chat messages through the chat API.
- Display the live roster.
- Display the plan under a chat response.
- Display the delegation trace.
- Show explicit status for successful, cached, skipped, or failed calls.
- Preserve a session ID between turns.
- Provide a session reset action.
- Require no build step to be usable when served by the supervisor.

## 16. Acceptance Criteria

The implementation is acceptable when:

1. A user can submit a goal and receive a final supervisor answer.
2. The supervisor records a plan before delegation.
3. A user request requiring one specialist is delegated to exactly the appropriate agent.
4. A request requiring multiple specialists combines their responses into one answer.
5. Registering a new agent makes it available on the next supervisor request without supervisor restart.
6. Repeating the same request to the same agent in one turn is cached and not re-sent.
7. Delegation stops when the configured delegation budget is reached and the supervisor gives a bounded answer.
8. A repeated or parallel pre-plan delegation is refused and redirected to planning.
9. Removing or stopping an agent removes it from live delegation tools or marks it unreachable.
10. An unreachable agent is not used for delegation.
11. Agent cards change, and the supervisor observes the updated description/skills after refresh.
12. A specialist agent receives only a self-contained request and no conversation history.
13. Invalid or unreachable agent registration is reported as a client/registration error.
14. Registry writes can be token protected.
15. `/healthz` and `/readyz` behave independently of model traffic and agent availability.
16. The API rejects empty and over-limit chat messages.
17. The browser shows plan and trace data for a turn.
18. Session context persists across turns with a reused session ID and resets with the reset operation.
19. Supervisor and agent containers can be built independently.
20. The supervisor container contains no specialist agent implementation.
21. A specialist agent can be deployed independently and self-register with the supervisor.
22. Separate deployment/release automation is available for the supervisor and agents.
23. LLM credentials and registry secrets are injectable and excluded from source configuration.
24. A turn trace is available for debugging that identifies all actual agent calls.

## 17. Verification Scenarios

Minimum verification scenarios:

1. **No agents**
   - Start the supervisor with an empty roster.
   - Submit a user request.
   - Verify a clear no-specialist answer and ready service status.

2. **Single specialist**
   - Onboard a time specialist.
   - Ask for the current time in a timezone.
   - Verify plan, A2A call, and final answer.

3. **Multiple specialists**
   - Onboard time and travel specialists.
   - Ask for a destination arrival time based on origin departure, duration, and timezone conversion.
   - Verify both agent calls and synthesized answer.

4. **Runtime onboarding**
   - Start the supervisor and a specialist separately.
   - Verify the specialist appears without supervisor restart.

5. **Agent outage**
   - Stop a registered agent.
   - Verify liveness changes to unreachable and it is excluded from live tools.

6. **Duplicate delegation**
   - Ask the model to make the same agent/request twice.
   - Verify the second call is cached and no second A2A request is sent.

7. **Plan-first enforcement**
   - Force or induce a delegation attempt before planning.
   - Verify the call is blocked and planning is required.

8. **Budget exhaustion**
   - Make the turn exceed the delegation limit.
   - Verify no further agent call is sent and the final answer is bounded.

9. **Independent container release**
   - Build and deploy a new specialist container.
   - Verify supervisor rollout is not required.

10. **Card update**
    - Redeploy an agent with a changed description or skill.
    - Verify routing metadata reflects the change after refresh.

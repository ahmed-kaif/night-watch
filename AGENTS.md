# Agent instructions

We are in a 4-hour contest: build an HTTP API from SPEC.md, graded automatically.

## Rules
- SPEC.md is the source of truth. Match paths, field names, types and status codes exactly.
- If the spec is ambiguous, ask. Do not invent behaviour.
- Stack: Python, FastAPI, Pydantic. Routes in app/main.py, models in app/schemas.py, rules in app/logic.py.
- Keep it simple: no database, auth or extra dependency unless the spec needs it.
- Every rule and error case gets a test in tests/. Run `python -m pytest -q` after each change.
- Never edit an expected value from the public test cases to make a test pass.
- Never commit secrets. Keep GET /health returning 200.
- Small commits. We must be able to explain every line in a code walkthrough.

## Workflow
1. Read SPEC.md; list endpoints, rules, edge cases and open questions. Wait for approval.
2. Add public test cases as tests.
3. Implement one endpoint at a time.
4. Review against SPEC.md for edge cases: missing, null, wrong type, empty, boundary, duplicate.

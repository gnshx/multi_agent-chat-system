# AgentTeam
A single-host engineering room for trusted operators. Python 3.12, Git, PostgreSQL via pgserver. No GPU or model download required.

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python smoke.py
    .venv/bin/python app.py

Open http://127.0.0.1:8181 on the host or through SSH port forwarding. Start only one instance per DATA directory. Default artifacts/ holds PostgreSQL, worktrees and run logs. Never commit this directory. The smoke test uses disposable data and scripted workers that deliberately fail their first verification.

## Enable execution
Set process environment variables before starting. A systemd EnvironmentFile can use the following format. Substitute a trusted repository with an initial commit, its actual test command and installed, authenticated adapters.

    REPO=/absolute/path/to/repo
    WORKERS='{"codex":["/absolute/path/to/codex-wrapper"],"agy":["/absolute/path/to/agy-wrapper"],"claude":["/absolute/path/to/claude-wrapper"]}'
    TESTS='["python3","-m","unittest","discover"]'
    TIMEOUT=600
    ATTEMPTS=2
    RUN_BUDGET=30

Each adapter receives JSON on stdin containing task and recent history. Modify the current worktree, write diagnostics to stdout, exit zero for success. Do not publish or change branches. Only configure providers you have authorized. Missing roles fall back to the first configured worker. Commands and tests run with host account privileges. Worktrees provide change isolation only. Use a dedicated account for untrusted code. All nonignored worktree changes are staged. Inspect diffs for secrets. Chat, logs and context may contain sensitive information.

## Workflow
Enter comma or newline separated work, then run the draft. Each milestone starts at repository HEAD. Contracts precede implementation, then integration tests, independent review and owner approval. One serial queue prevents competing writes. Tests must pass for each implementation, including contracts. Retry preserves files and previous evidence. Cancellation and interrupted jobs pause for manual resumption within attempt limits. Exhausted jobs require inspection and replanning. The budget counts task attempts per milestone, not provider charges.

Inspect team/<milestone> with git diff before review. Use a separate reviewer display name and enter evidence in Evidence & controls. The owner signs off last. Names are self-declared, so this is a trusted single-user workflow. Merge or deploy manually. There is no remote runner, automatic merge, identity service, or adaptive model routing.

Optional review service at BRIDGE (default http://127.0.0.1:8182) accepts POST /reviews with task_id, source, context, returning id. Import reads GET /reviews/<id> and creates a new draft from approved response text. For integration testing set TEST_BRIDGE=1 and BRIDGE pointing to a disposable review instance when running smoke.py.

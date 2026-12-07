# Demo walkthrough

A five-minute path from a clean machine to a verified repair.

## 1. Pull the sandbox image

The image is built by the `release` workflow and pushed to GHCR.

```bash
# make the package public once under GitHub -> Packages -> settings,
# or authenticate first:
# echo $GITHUB_TOKEN | docker login ghcr.io -u <user> --password-stdin

docker pull ghcr.io/u7465990/java-repair-agent-d4j-runner:2.0
docker tag ghcr.io/u7465990/java-repair-agent-d4j-runner:2.0 d4j-runner:2.0
```

## 2. Show the buggy baseline (no model calls)

```bash
uv sync
uv run java-agent d4j smoke -p Lang -b 1
```

Expected output:

```text
compile: ok
trigger tests: 1
baseline failing: 3
  - org.apache.commons.lang3.math.NumberUtilsTest::TestLang747
  - org.apache.commons.lang3.time.DateUtilsTest::testLANG799_DE_OK
  - org.apache.commons.lang3.time.DateUtilsTest::testLANG799_EN_WITH_DE_LOCALE
```

The two `DateUtilsTest` failures are locale noise; the trigger test is the real target.

## 3. Let the agent repair it

```bash
export JAVA_AGENT_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
export LLM_API_KEY=...
uv run java-agent run -p Lang -b 1 --model openai:qwen-plus
```

A successful run ends with:

```text
fixed in 2 attempt(s)
compile_ok=True
failing=2
new_failures=[]
trigger_failing=[]
audit_ok=True
```

Artifacts: `work/Lang-1/patch.diff`, `report.md`, `trajectory-*.jsonl`.

## 4. Crash and resume

Send `Ctrl+C` during the agent phase, then:

```bash
uv run java-agent resume -p Lang -b 1 --model openai:qwen-plus
```

The graph continues from `work/Lang-1/checkpoints.sqlite`.

## 5. Approval interrupt

If the model runs a destructive command (`git push`, `rm -rf`), the CLI exits with code 3
and prints the command. Review it, then:

```bash
uv run java-agent resume -p Lang -b 1 --model openai:qwen-plus --approve
```

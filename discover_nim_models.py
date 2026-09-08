#!/usr/bin/env python3
"""
NIM Model Discovery and Testing Script

Discovers available NIM models via FCC proxy, tests connectivity with
retry logic, and selects the top 10 most stable models for project use.

Features:
- Model discovery from common NIM identifiers
- 3-attempt connectivity test per model
- Exponential backoff between retries
- Automatic failover to next model on failure
- Updates .env with selected models
- Detailed reporting of results
"""

import json
import os
import re
import sys
import time
from pathlib import Path

# FCC configuration
FCC_BASE_URL = "http://127.0.0.1:8082"
FCC_API_KEY = "freecc"
FCC_MODEL = "claude-sonnet-4-20250514"

# Full model list (81 models) provided by user
# These are the complete set of NIM/ HuggingFace model identifiers to test
NIM_MODEL_PREFIXES = [
    "01-ai/yi-large",
    "adept/fuyu-8b",
    "ai21labs/jamba-1.5-large-instruct",
    "aisingapore/sea-lion-7b-instruct",
    "bigcode/starcoder2-15b",
    "databricks/dbrx-instruct",
    "deepseek-ai/deepseek-coder-6.7b-instruct",
    "deepseek-ai/deepseek-v4-flash-0731",
    "deepseek-ai/deepseek-v4-pro-0813",
    "google/codegemma-1.1-7b",
    "google/codegemma-7b",
    "google/deplot",
    "google/diffusiongemma-26b-a4b-it",
    "google/gemma-2b",
    "google/gemma-3-12b-it",
    "google/gemma-3-4b-it",
    "google/gemma-4-31b-it",
    "google/recurrentgemma-2b",
    "ibm/granite-3.0-3b-a800m-instruct",
    "ibm/granite-3.0-8b-instruct",
    "ibm/granite-34b-code-instruct",
    "ibm/granite-8b-code-instruct",
    "meta/codellama-70b",
    "meta/llama2-70b",
    "meta/llama-3.2-11b-vision-instruct",
    "meta/llama-3.2-90b-vision-instruct",
    "meta/llama-guard-4-12b",
    "meta/muse-glimmer-30b",
    "microsoft/kosmos-2",
    "microsoft/phi-3.5-moe-instruct",
    "microsoft/phi-3-vision-128k-instruct",
    "minimaxai/minimax-m3",
    "mistralai/codestral-22b-instruct-v0.1",
    "mistralai/mistral-7b-instruct-v0.3",
    "mistralai/mistral-large",
    "mistralai/mistral-large-2-instruct",
    "mistralai/mistral-nemotron",
    "mistralai/mixtral-8x22b-v0.1",
    "moonshotai/kimi-k2.6",
    "moonshotai/kimi-k3",
    "nvidia/ai-synthetic-video-detector",
    "nvidia/cosmos-reason2-8b",
    "nvidia/embed-qa-4",
    "nvidia/ising-calibration-1.5-31b",
    "nvidia/llama-3.1-nemoguard-8b-content-safety",
    "nvidia/llama-3.1-nemoguard-8b-topic-control",
    "nvidia/llama-3.1-nemotron-51b-instruct",
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "nvidia/llama-3.1-nemotron-safety-guard-8b-v3",
    "nvidia/llama-3.1-nemotron-ultra-253b-v1",
    "nvidia/llama-3.2-nemoretriever-1b-vlm-embed-v1",
    "nvidia/llama-3.2-nv-embedqa-1b-v1",
    "nvidia/llama3-chatqa-1.5-70b",
    "nvidia/llama-nemotron-embed-vl-1b-v2",
    "nvidia/mistral-nemo-minitron-8b-8k-instruct",
    "nvidia/nemotron-3.5-content-safety",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3-embed-1b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    "nvidia/nemotron-3-super-120b-a12b",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-4-340b-instruct",
    "nvidia/nemotron-4-340b-reward",
    "nvidia/nemotron-nano-3-30b-a3b",
    "nvidia/nemotron-parse",
    "nvidia/neva-22b",
    "nvidia/nvclip",
    "nvidia/nv-embedqa-mistral-7b-v2",
    "nvidia/riva-translate-4b-instruct",
    "nvidia/riva-translate-4b-instruct-v1.1",
    "nvidia/riva-translate-4b-instruct-v2",
    "nvidia/vila",
    "nv-mistralai/mistral-nemo-12b-instruct",
    "openai/gpt-oss-20b",
    "poolside/laguna-xs-2.1",
    "snowflake/arctic-embed-l",
    "writer/palmyra-creative-122b",
    "writer/palmyra-fin-70b-32k",
    "writer/palmyra-med-70b",
    "writer/palmyra-med-70b-32k",
    "zyphra/zamba2-7b-instruct",
]

# Testing configuration
TEST_RETRIES = 3  # Test each model 3 times
MAX_TOKENS = 512  # Small test token count
TEST_TIMEOUT = 60  # Per-request timeout in seconds
SELECT_COUNT = 10  # Number of best models to select

# Models that are NOT chat/instruct models (embeddings, reward, translate,
# vision-only, guard, etc.) - they cannot answer a text chat prompt reliably.
NON_CHAT_KEYWORDS = [
    "embed", "riva-translate", "reward", "nvclip", "deplot", "kosmos",
    "nemoguard", "content-safety", "topic-control", "safety-guard",
    "video-detector", "nemotron-parse", "arctic-embed", "neva",
    "vlm-embed", "ising-calibration", "llama-guard",
]

# Prefix required by FCC proxy so requests route to the real NIM model
# (bare IDs silently fall back to the default model).
NIM_PREFIX = "nvidia_nim/"


def is_chat_model(model_id: str) -> bool:
    """Filter out non-chat (embedding / reward / vision-only) models."""
    lower = model_id.lower()
    return not any(k in lower for k in NON_CHAT_KEYWORDS)


def normalize_model_id(model_id: str) -> str:
    """Ensure the model ID carries the nvidia_nim/ prefix for FCC routing."""
    if model_id.startswith(NIM_PREFIX):
        return model_id
    return NIM_PREFIX + model_id


def parse_response_text(resp) -> str:
    """Parse FCC response (standard Anthropic JSON or SSE event stream) and
    return the generated text. Empty string means no usable content."""
    body = resp.text
    stripped = body.lstrip()
    if stripped.startswith("event:"):
        parts = []
        for line in body.splitlines():
            if not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[6:])
            except (json.JSONDecodeError, ValueError):
                continue
            if data.get("type") == "content_block_delta":
                txt = (data.get("delta") or {}).get("text")
                if txt:
                    parts.append(txt)
        return "".join(parts).strip()
    # Standard Anthropic JSON response
    try:
        result = resp.json()
    except (json.JSONDecodeError, ValueError):
        return ""
    blocks = result.get("content", [])
    texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
    return "".join(texts).strip()


def get_fcc_url():
    """Construct FCC API URL."""
    return f"{FCC_BASE_URL.rstrip('/')}/v1/messages"


def test_model_connectivity(model_id, test_prompt="測試連接"):
    """
    Test if a NIM model is reachable via FCC service.

    Args:
        model_id: The model identifier to test
        test_prompt: Small prompt to use for connectivity test

    Returns:
        bool: True if model responds successfully, False otherwise
    """
    url = get_fcc_url()
    headers = {
        "Authorization": f"Bearer {FCC_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": normalize_model_id(model_id),
        "max_tokens": MAX_TOKENS,
        "system": "You are a test assistant.",
        "messages": [{"role": "user", "content": test_prompt}],
    }

    import requests

    overall_deadline = time.time() + TEST_TIMEOUT  # wall-clock cap per attempt

    for attempt in range(TEST_RETRIES):
        try:
            resp = requests.post(url, headers=headers, json=payload,
                                 timeout=TEST_TIMEOUT, stream=True)
            if resp.status_code == 200:
                # Read the streamed body with a hard wall-clock deadline,
                # because SSE keepalive bytes defeat requests' read timeout.
                chunks = []
                for chunk in resp.iter_content(chunk_size=1024):
                    chunks.append(chunk)
                    if time.time() > overall_deadline:
                        raise TimeoutError("overall read deadline exceeded")
                resp._content = b"".join(chunks)  # make resp.text work

                # Parse JSON or SSE stream; require actual generated text
                combined_text = parse_response_text(resp)
                if combined_text:
                    return True  # Model responded with content

            # If we got here, the response wasn't successful
            # Wait with exponential backoff before retry
            if attempt < TEST_RETRIES - 1:
                backoff = 2 ** attempt
                time.sleep(min(backoff, 10))

        except Exception as e:
            # Connection error - retry with backoff
            if attempt < TEST_RETRIES - 1:
                backoff = 2 ** attempt
                time.sleep(min(backoff, 10))
            else:
                # Last attempt failed
                pass

    return False


def discover_nim_models(model_candidates=None):
    """
    Discover and test NIM models for connectivity.

    Args:
        model_candidates: List of model IDs to test. If None, uses defaults.

    Returns:
        dict: {
            'successful': [model_id, ...],  # Top performing models
            'failed': [model_id, ...],      # Models that failed all tests
            'metrics': {model_id: {'attempts': int, 'successes': int, 'avg_response': float}, ...}
        }
    """
    if model_candidates is None:
        # Only test chat-capable models; embedding/reward/vision-only models
        # cannot reliably answer a text prompt.
        model_candidates = [m for m in NIM_MODEL_PREFIXES if is_chat_model(m)]

    print(f"=== NIM Model Discovery Starting ===")
    print(f"Testing {len(model_candidates)} model candidates")
    print(f"Configuration: {TEST_RETRIES} retries per model, {MAX_TOKENS} max tokens")
    print()

    results = {
        'successful': [],
        'failed': [],
        'metrics': {}
    }

    for idx, model_id in enumerate(model_candidates, 1):
        print(f"[{idx}/{len(model_candidates)}] Testing: {model_id}")

        successes = 0
        total_attempts = 0

        for test_num in range(TEST_RETRIES):
            success = test_model_connectivity(model_id, f"測試 {test_num + 1}")
            total_attempts += 1
            if success:
                successes += 1
            # Small delay between tests
            if test_num < TEST_RETRIES - 1:
                time.sleep(1)

        # Store metrics
        results['metrics'][model_id] = {
            'attempts': total_attempts,
            'successes': successes,
            'success_rate': successes / TEST_RETRIES if TEST_RETRIES > 0 else 0,
        }

        status = "PASS" if successes > 0 else "FAIL"
        print(f"  Result: {status} ({successes}/{TEST_RETRIES} successes)")

        if successes > 0:
            results['successful'].append(model_id)
        else:
            results['failed'].append(model_id)

        # Delay between models to avoid rate limiting
        if idx < len(model_candidates):
            time.sleep(2)

    # Sort successful models by success rate (descending), then by fewer attempts
    results['successful'].sort(
        key=lambda m: (
            results['metrics'][m]['success_rate'],
            -results['metrics'][m]['attempts']
        ),
        reverse=True
    )

    # Select top SELECT_COUNT models
    selected = results['successful'][:SELECT_COUNT]
    results['selected'] = selected

    print()
    print(f"=== Discovery Complete ===")
    print(f"Successful models: {len(results['successful'])}")
    print(f"Selected top {SELECT_COUNT}: {selected}")
    print(f"Failed models: {len(results['failed'])}")

    return results


def update_env_with_selected_models(selected_models, env_path=".env"):
    """
    Update the .env file with selected models for failover configuration.

    Args:
        selected_models: List of selected model IDs
        env_path: Path to the .env file
    """
    env_file = Path(env_path)

    if not env_file.exists():
        print(f"Error: .env file not found at {env_path}")
        return False

    # Read existing .env content
    with open(env_file, 'r', encoding='utf-8') as f:
        content = f.read()

    # Update FCC_FAILOVER_MODELS
    models_str = ",".join(selected_models)
    old_failover_line = None
    new_failover_line = f"FCC_FAILOVER_MODELS={models_str}"

    # Find and replace the FCC_FAILOVER_MODELS line
    lines = content.split('\n')
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("FCC_FAILOVER_MODELS="):
            new_lines.append(new_failover_line)
            old_failover_line = stripped
        else:
            new_lines.append(line)

    if old_failover_line is None:
        # Add at the end if not found
        new_lines.append(new_failover_line)

    # Write updated content
    with open(env_file, 'w', encoding='utf-8') as f:
        f.write('\n'.join(new_lines))

    print(f"Updated {env_path}: FCC_FAILOVER_MODELS={models_str}")
    return True


def generate_failover_chain(selected_models):
    """
    Generate a failover chain configuration for the orchestrator.

    Args:
        selected_models: List of selected model IDs (ordered by preference)

    Returns:
        str: Configuration text for failover setup
    """
    chain_lines = ["# NIM Model Failover Chain (auto-generated)"]
    chain_lines.append(f"# Primary model: {selected_models[0] if selected_models else 'N/A'}")
    chain_lines.append("")
    chain_lines.append("# Order matters - first available model will be used")
    chain_lines.append(f"FCC_MODEL={selected_models[0] if selected_models else FCC_MODEL}")
    chain_lines.append(f"FCC_FAILOVER_MODELS={','.join(selected_models)}")
    chain_lines.append("")
    chain_lines.append("# Retry configuration")
    chain_lines.append(f"FCC_RETRIES=3")
    chain_lines.append(f"FCC_MAX_TOKENS=4096")
    chain_lines.append(f"FCC_REQUEST_TIMEOUT=30")
    chain_lines.append("")

    return "\n".join(chain_lines)


def main():
    """Main entry point for NIM model discovery and testing."""
    print("=" * 60)
    print("NIM Model Discovery & Testing Script")
    print("=" * 60)
    print()

    # Step 1: Discover and test models
    results = discover_nim_models()

    # Step 2: Select top 10 models
    selected = results.get('selected', [])

    if not selected:
        print("⚠️  No models passed the connectivity test!")
        print("   All tested models failed. This may indicate:")
        print("   - FCC service is down or rate-limited")
        print("   - Network connectivity issues")
        print("   - All NIM model identifiers are incorrect")
        return 1

    print(f"\n✅ Selected {len(selected)} models for project use")

    # Step 3: Update .env with selected models
    env_updated = update_env_with_selected_models(selected)

    if env_updated:
        print("✅ .env file updated with new failover configuration")

    # Step 4: Generate failover chain config
    failover_config = generate_failover_chain(selected)
    print("\n" + "=" * 60)
    print("FAILOVER CHAIN CONFIGURATION")
    print("=" * 60)
    print(failover_config)
    print("=" * 60)

    # Step 5: Summary report
    print("\n" + "=" * 60)
    print("TEST SUMMARY")
    print("=" * 60)
    print(f"Total models tested: {len(results['metrics'])}")
    print(f"Successful models: {len(results['successful'])}")
    print(f"Selected for use: {len(selected)}")
    print(f"Failed models: {len(results['failed'])}")
    print()

    # Show detailed metrics
    print("Model Metrics (success rate / attempts):")
    for model_id in sorted(results['metrics'].keys(),
                          key=lambda m: results['metrics'][m]['success_rate'],
                          reverse=True):
        metrics = results['metrics'][model_id]
        status = "PASS" if metrics['success_rate'] > 0 else "FAIL"
        print(f"  {status} {model_id}: {metrics['successes']}/{metrics['attempts']} "
              f"({metrics['success_rate']:.0%} success)")

    # Write selected models to a reference file
    report_path = Path("nim_model_selection_report.json")
    with open(report_path, 'w', encoding='utf-8') as f:
        json.dump({
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
            'total_tested': len(results['metrics']),
            'successful': len(results['successful']),
            'selected': selected,
            'failed': results['failed'],
            'metrics': results['metrics'],
        }, f, ensure_ascii=False, indent=2)

    print(f"\nReport written to: {report_path}")

    return 0


if __name__ == "__main__":
    # Windows 主控台 cp950 無法輸出 emoji，強制 UTF-8 輸出避免 UnicodeEncodeError
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n\nScript interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n! Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
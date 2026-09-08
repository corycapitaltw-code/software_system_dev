# Orchestrator.py Correction Plan

## 1. Requirement Confirmation
The goal is to fix `orchestrator.py` to support targeted test case execution, handle API rate limits more robustly, and ensure data integrity before proceeding to downstream stages.

### Functional Requirements:
- **Case Selection**: Add `--case <case_id>` CLI argument. 
- **Data Source**: If `--case` is provided, load `project_context` and `user_prompt` from `test_cases.yaml`.
- **Default Behavior**: If no `--case` is provided, use the hardcoded defaults (as currently implemented).

### Stability Requirements:
- **Retry Sleep**: Add `time.sleep(2)` in the general retry loop of `call_anthropic_messages`.
- **Rate Limit Handling**: Specifically detect "rate limit" or "Provider API request failed" and apply a longer wait (5 seconds) before retrying.

### Output Validation:
- **Non-Empty Check**: Verify that `main_art.artifact` is not empty/null before saving and proceeding. If empty, trigger a retry of the skill execution.

---

## 2. Test Plan

### Scenario 1: CLI Argument Parsing
- **Test**: Run `python orchestrator.py --case TC001`.
- **Expected**: Correct `project_context` and `user_prompt` from `test_cases.yaml` (TC001) are used.
- **Test**: Run `python orchestrator.py` (no args).
- **Expected**: Defaults are used.
- **Test**: Run `python orchestrator.py --case INVALID`.
- **Expected**: Error message indicating case not found.

### Scenario 2: Rate Limit & Stability
- **Mock/Simulate**: Mock `requests.post` to return a 429 status or a "rate limit" text in the body.
- **Expected**: Verify that `time.sleep(5)` is called and the loop continues until `FCC_RETRIES` is reached or success occurs.

### Scenario 3: Empty Output Validation
- **Mock/Simulate**: Mock `call_anthropic_messages` to return an empty string or a JSON that parses to an empty dict.
- **Expected**: `execute_skill` or the stage loop should detect the empty artifact and trigger a retry.

---

## 3. Implementation Strategy
- Update `if __name__ == "__main__":` block to use `argparse`.
- Modify `call_anthropic_messages` to include the requested sleep logic.
- Wrap `execute_skill` call in `_run_stages` with a validation loop that ensures the resulting artifact is meaningful.

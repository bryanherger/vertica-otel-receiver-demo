## Summary

<!-- What does this change do and why? -->

## Test plan

- [ ] `ruff check src tests`
- [ ] `mypy src`
- [ ] `pytest`
- [ ] `VERTICA_INTEGRATION=1 pytest tests/integration/test_vertica_live.py` (if applicable)

## Checklist

- [ ] Tests added or updated
- [ ] Documentation updated
- [ ] No secrets, customer data, or real log excerpts with sensitive values
- [ ] Backward compatibility considered

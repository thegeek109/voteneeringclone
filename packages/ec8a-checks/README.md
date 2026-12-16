# ec8a-checks

`vectors.json` holds shared test cases for the Form EC8A checks that run on
the agent's own figures (arithmetic, over-voting, register, implausible
turnout or result).

The same rules exist twice:

- `apps/api/app/services/checks.py` (`own_checks`), the authority, which also
  runs the checks that need the photo reading or other polling units;
- `apps/web/src/lib/ec8a/checks.ts` (`ownChecks`), run on the phone while the
  agent types.

Both test suites run every case here and must produce identical findings, so
the two copies cannot drift apart. When a rule or message changes, change
both files and this one together.

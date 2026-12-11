# Zero-plan execution ratios in the main calculation

The private calculation applies the missing-plan policy to both direct SUM ratios
and IIF selectors between subdivision totals and employee totals. A zero or NULL
aggregate plan uses actual turnover: execution is 100% for nonzero actual turnover,
and 0% when actual turnover is zero or absent. A nonzero target retains fact/plan,
including negative actual turnover from returns.

The former regex recognized direct SUM divisions only. It also removed the legacy
`SUM(IIF(plan=0,1,plan))` denominator protection throughout the batch. Together,
these changes could leave an IIF-selected denominator at zero and fail SQL Server
with error 8134 while consuming the calculation results.

The adapter now recognizes balanced aggregate expressions, OVER windows, nested
NULLIF wrappers, parentheses, and IIF branches containing the same metric kind.
It normalizes legacy one-dollar expressions only within recognized execution
ratios. Every generated division has a NULLIF denominator even inside CASE,
because SQL Server may evaluate expressions before selecting a CASE branch.
Standalone plan projections and unrelated monetary ratios are preserved.
Comments and SQL string literals are excluded from expression matching.

Deploy the portal update and start a new main calculation. Installed source
procedures need no manual alteration: the patch is applied to the private batch
at runtime. Failed historical runs remain in history; existing saved payouts are
not rewritten by deploying this change. A successful new calculation is required.

Validation covers actual and forecast fields, both selected scopes, zero/NULL and
nonzero plans and actual turnover, mixed employee plans, nested windows, aliases,
comments, and unsupported selectors. SQL expression semantics are checked using
SQLite; generation of the supplied installed All/Separate definitions was checked
offline. Live SQL Server execution must be verified by the new production run.

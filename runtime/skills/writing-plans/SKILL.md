---
name: writing-plans
description: Produce an actionable implementation plan for a requested change with multiple dependencies or an explicit planning deliverable.
---

# Implementation plan

Read the current request, accepted constraints, relevant files and test entry
points. Carry prior approvals forward within their original scope. Ask only about
a missing decision that blocks safe work.

Every plan MUST start with this header:

    Goal: <observable outcome>
    Scope: <affected components and exclusions>
    Acceptance: <checks that establish completion>

For each step, identify its dependencies, exact paths, concrete change, test or
verification command, expected result and recovery action. Start with a failing
case for a defect. Prefer independent, reversible changes. Flag external costs,
data migrations and operations requiring explicit authorization. Check the plan
against the original requirements and remove speculative steps.

If asked only for a plan, return it inline unless a file was requested. For a
requested file, allocate a delivery path with sandbox-file and verify it. If the
user already requested execution, continue through the steps in this session.
Use a separate durable Job only for an authorized, independent, reviewable unit
when the capability is available. Otherwise implement and verify locally.
Do not require worktrees, nested agents, a second approval or a commit per step.
Keep the platform's actual confirmation requirements intact.

# Skills that are written but not installed

Note: thinking something up without web research is now the installed skill `creative-session`
(docs/CREATIVE.md). `idea-brainstorm` below stays parked because it needs web access.

`idea-brainstorm` (PRD S16, P1) is kept here and is **not** copied into the image.

## Why it is off

The skill does market research on the web. The PRD's protection against instructions hidden
in web pages is "research runs as a subagent with a fresh context". In Hermes v2026.9.24 that
cannot be enforced by configuration:

- A subagent only gets tools its parent has (`tools/delegate_tool_toolsets.py`: explicit
  toolsets are intersected with the parent's). To give the subagent `web`, the secretary
  itself must have `web`, in the same context as the task and report tools.
- A `delegate_task` call that leaves out `toolsets` passes the parent's whole tool set on,
  so the subagent would hold tasks, reports and web together.

With `web` on, a page could tell the agent to change or drop tasks, rewrite its memory or the
glossary, add scheduled messages, or put task text and report totals into a URL it fetches.
It still could not message anyone but the owner or run commands.

## Turning it on

1. Decide how research is isolated. The safe way is a third MCP tool (`market_research`) that
   runs the search in its own process with no access to tasks or reports and returns a summary;
   then the agent never needs `web`. The quick way is to accept the risk above.
2. For the quick way: in `config.yaml` remove `web` and `delegation` from
   `agent.disabled_toolsets` and add them to `platform_toolsets.telegram`.
3. `git mv skills-p1/idea-brainstorm skills/` and rebuild.
4. Put back the evening line "Есть идеи, которые хочешь обсудить?" (S17) in
   `skills/evening-summary/SKILL.md`.

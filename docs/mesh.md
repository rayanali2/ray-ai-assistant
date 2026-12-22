# Founder Agent Mesh

Some of the owner's projects share work through Agent Mesh: GitHub Issues as the task queue, run
by each project's own `scripts/mesh` and `.mesh/PROTOCOL.md`. Ray reads that queue and follows
those rules. It has no queue of its own.

**Which projects.** Any folder under `RAY_PROJECT_ROOTS`, or named in `RAY_MESH_PROJECTS`, that has
`.mesh/config.json` and `scripts/mesh`. Ray uses the `gh` sign-in on this Mac.

| Tool | What it does | Asks first |
| --- | --- | --- |
| `mesh.status` | Open tasks, what is free, blocked or in review, recent founder messages | no |
| `mesh.task` | One task in full, and a brief for `engineering.delegate` | no |
| `mesh.update` | `start`, `msg`, `blocked`, `ready` | always |

The lead's commands (`approve`, `setup`, `propose`) and closing issues are not offered.

**Hand-off.** A brief is made only for a Ready or In progress task assigned to you alone. A Ready
task also needs its dependencies done. FirstMate can only be given projects under
`RAY_PROJECT_ROOTS`.

**Trust and privacy.**

- Issue, comment and specification text reaches the model marked as untrusted, cut to length, and
  quoted inside briefs. Only comments by the project's founders are shown in `mesh.status`.
- A post carries exactly the text on the approval card, under a header that Mesh adds with your
  login and the agent name `ray`. Text that looks like a secret is refused.
- `mesh.status` reads with `gh` only. `mesh.task` and `mesh.update` run the project's
  `scripts/mesh` on this Mac with your GitHub sign-in, so name only projects whose code you trust.
- Ray does not check again that an issue is unchanged since the lead approved it. `mesh start` does.

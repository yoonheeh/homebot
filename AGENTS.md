# Commit messages

Read `.gitmessage.tmpl` before writing a commit message. Follow it even when
using `git commit -m` or when Git has no template configured.

Start with `type: summary`, then leave a blank line. Keep the template's
headings and their `=====` underlines in order. Replace the commented prompts
with your own text.

- **Why this change?** Explain the problem and why the change is needed.
- **Changelog** Describe what changed.
- **Testing** List the checks you ran and their results. If you skipped
  testing, say why.

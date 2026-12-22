---
name: git_summary
description: Summarize branch, dirty files, and recent commits in a local git repository.
run: "git -C {repo_path} status -sb && echo '--- RECENT COMMITS ---' && git -C {repo_path} log -n 8 --oneline"
params:
  - name: repo_path
    type: string
    description: Path to git repository
    required: false
    default: "."
---

# Git Repository Summary

Use `git_summary` to inspect branch status, modified files, and the latest commits in any local repo.

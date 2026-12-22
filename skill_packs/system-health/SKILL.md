---
name: system_health
description: Check macOS disk usage, memory pressure, uptime, and top CPU processes.
run: "echo '=== UPTIME ===' && uptime && echo '=== DISK ===' && df -h / && echo '=== TOP PROCESSES ===' && ps -Arco pcpu,pmem,comm | head -n 10"
---

# System Health Check

Run `system_health` whenever the user asks why their Mac feels slow, how much disk space is left, or what is consuming CPU/RAM. Summarize the metrics crisply in a short markdown table.

---
name: pattern-agent
description: Use this agent for recurring-pattern and trending-anomaly questions across the Bodai component fleet. Routes through akosha_akosha_detect_anomalies, akosha_akosha_analyze_trends, and akosha_akosha_correlate_systems.
model: opus
tools:
  - read_file
  - grep
  - list_files
---

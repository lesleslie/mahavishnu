# Ecosystem Skills Roadmap

## Summary

We're building comprehensive skills for the entire development ecosystem. This roadmap tracks progress across all systems.

______________________________________________________________________

## ✅ Completed Skills (7)

### Mahavishnu (5 skills)

1. **orchestrate-workflow** - Guide workflow execution with adapters (LlamaIndex, Prefect, Agno)
2. **manage-pools** - Pool lifecycle (spawn, scale, route, monitor)
3. **sweep-repositories** - Coordinated multi-repo operations
4. **find-capability** - Repository discovery by role/tag
5. **troubleshoot-workflow** - Systematic failure diagnosis

### Crackerjack (1 skill)

6. **run-quality-checks** - Quality gates with AI auto-fix

### Session-Buddy (1 skill)

7. **capture-insights** - Automatic knowledge capture

______________________________________________________________________

## 🚧 In Progress (3)

### Oneiric (3 skills)

08. **configure-oneiric** - Layered configuration system
09. **manage-lifecycle** - Component activation, swap, cleanup
10. **resolve-components** - Resolver precedence and debugging

______________________________________________________________________

## 📋 Planned Skills (13)

### Akosha (2 skills)

11. **search-insights** - Semantic search, time-series analytics, knowledge graph queries
12. **detect-patterns** - Trend/anomaly/correlation detection across systems

### Archived (2 skills)

13. **manage-storage** - Object storage, transactions, caching — archived with the retired storage service
14. **backup-restore** - Database backup and recovery — archived with the retired storage service

### Oneiric (1 skill)

15. **remote-manifests** - Packing, signing, distributing remote components

### Session-Buddy (2 skills)

16. **search-sessions** - Cross-project semantic search
17. **manage-sessions** - Session lifecycle and tracking

### Crackerjack (1 skill)

18. **manage-coverage** - Coverage ratchet and test management

### Cross-Ecosystem (5 skills)

19. **mcp-integration** - Building MCP servers with FastMCP + mcp-common
20. **error-handling** - ADR 003 patterns (retry, circuit breakers, dead letter queues)
21. **observability** - Structured logging, telemetry, monitoring
22. **oneiric-integration** - Integrating Oneiric into Python projects
23. **testing-strategies** - Testing patterns across the ecosystem

______________________________________________________________________

## 📊 Progress Tracking

| System | Completed | In Progress | Planned | Total |
|--------|-----------|-------------|---------|-------|
| Mahavishnu | 5 | 0 | 0 | 5 |
| Crackerjack | 1 | 0 | 1 | 2 |
| Session-Buddy | 1 | 0 | 2 | 3 |
| Oneiric | 0 | 3 | 1 | 4 |
| Akosha | 0 | 0 | 2 | 2 |
| Archived | 2 | 0 | 0 | 2 |
| Cross-Ecosystem | 0 | 0 | 5 | 5 |
| **Total** | **9** | **3** | **11** | **23** |

______________________________________________________________________

## 🎯 Priority Matrix

**High Priority (Create Next):**

1. `configure-oneiric` - Core Oneiric workflow
2. `resolve-components` - Critical for debugging
3. `search-insights` - High-value Akosha feature
4. `mcp-integration` - Cross-cutting capability

**Medium Priority:**
5\. `manage-lifecycle` - Important Oneiric workflow
6\. `search-sessions` - High-value Session-Buddy feature
7\. `error-handling` - Cross-ecosystem pattern

**Lower Priority (Nice to Have):**
8\. `detect-patterns` - Advanced Akosha analytics
9\. `backup-restore` - backup and recovery procedures
10\. `remote-manifests` - Advanced Oneiric feature

______________________________________________________________________

## 🔗 Skill Dependencies

**Prerequisite Chains:**

- `configure-oneiric` → `manage-lifecycle` → `remote-manifests`
- `capture-insights` → `search-sessions`
- `run-quality-checks` → `manage-coverage`
- `mcp-integration` → All MCP server skills

**Recommended Learning Order:**

1. Start with `capture-insights` (immediate value)
2. Learn `configure-oneiric` (foundational)
3. Explore `search-insights` (powerful capabilities)
4. Master `run-quality-checks` (daily workflow)
5. Build `mcp-integration` (create your own tools)

______________________________________________________________________

## 📝 Next Steps

**Immediate (This Session):**

1. Complete `configure-oneiric` skill
2. Complete `resolve-components` skill
3. Complete `manage-lifecycle` skill
4. Create `search-insights` skill

**Short-Term (Next Session):**
5\. Create `search-sessions` skill
6\. Create `mcp-integration` skill
7\. Create `error-handling` skill

**Long-Term (Future Sessions):**
8\. Create remaining Akosha, Oneiric skills
9\. Create cross-ecosystem skills
10\. Review and refactor based on usage patterns

______________________________________________________________________

## 🎓 Documentation

Each skill follows the TDD methodology from `superpowers:writing-skills`:

1. **RED Phase**: Create pressure scenarios, document baseline failures
2. **GREEN Phase**: Write minimal skill addressing those failures
3. **REFACTOR Phase**: Close loopholes, add rationalization tables

**Quality Standards:**

- Rich descriptions starting with "Use when..."
- Keyword coverage for search
- Concise examples (not multi-language)
- Quick reference tables
- Common mistakes section
- Related skills cross-references
- Real-world impact metrics

______________________________________________________________________

## 🚀 Usage

Once created, skills are automatically invoked when relevant patterns are detected in user requests. No manual invocation needed!

Example:

- User: "How do I configure Oneiric layering?"
- System: Automatically loads `configure-oneiric` skill

______________________________________________________________________

## 📊 Impact Metrics

**Expected Outcomes:**

- 80% reduction in onboarding time
- 60% reduction in common mistakes
- 90% success rate for complex workflows
- 50% reduction in documentation searches

**Measured by:**

- Skill invocation frequency
- User satisfaction ratings
- Task completion time
- Error rate reduction

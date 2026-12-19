# Ecosystem Skills Tooling

Tools for discovering, searching, and visualizing relationships between the 24 ecosystem skills.

## Overview

The skill tooling consists of two complementary command-line utilities:

1. **`skill-finder`** - Fuzzy search and discovery
2. **`skill-map`** - Dependency mapping and visualization

Both tools parse the 24 ecosystem skills to provide intelligent search and relationship analysis.

## Installation

```bash
# From the skills directory
cd /Users/les/.agents/skills

# Install dependencies (if not already installed)
pip install typer rich networkx fuzzywuzzy pyyaml

# No package installation needed - tools run directly
```

## Quick Start

### Skill Finder - Search Skills

```bash
# Fuzzy search for skills
python skill_finder_cli.py search "workflow"
python skill_finder_cli.py search "testing" --limit 10

# List all skills
python skill_finder_cli.py list

# List skills by system
python skill_finder_cli.py list --system mahavishnu

# Show skill details
python skill_finder_cli.py show orchestrate-workflow

# Show system distribution
python skill_finder_cli.py systems
```

### Skill Map - Visualize Relationships

```bash
# Generate Mermaid graph
python skill_map_cli.py graph --format mermaid

# Generate Graphviz DOT file
python skill_map_cli.py graph --format graphviz --output skills.dot

# Generate JSON for web visualization
python skill_map_cli.py graph --format json --output skills.json

# Find learning path between skills
python skill_map_cli.py path orchestrate-workflow error-handling

# Show all paths
python skill_map_cli.py path orchestrate-workflow error-handling --all

# Show skill clusters by system
python skill_map_cli.py clusters

# Find orphaned skills (no relationships)
python skill_map_cli.py orphans

# Show most central skills (PageRank)
python skill_map_cli.py central

# Show prerequisites for a skill
python skill_map_cli.py prerequisites orchestrate-workflow

# Show comprehensive statistics
python skill_map_cli.py stats

# Find bridge skills (critical connections)
python skill_map_cli.py bridges

# Show central topics (betweenness centrality)
python skill_map_cli.py topics

# Show system connection matrix
python skill_map_cli.py matrix
```

## Usage Examples

### Example 1: Finding the Right Skill

**Scenario:** You're implementing a test workflow and need to know which skills to use.

```bash
$ python skill_finder_cli.py search "test workflow"

🔍 Search Results: 'test workflow'

Score | Skill              | Match Type | Matched Terms
------|--------------------|------------|---------------
100%  | testing-strategies | exact      | testing, strategies
 85%  | orchestrate-workflow | keyword    | workflow
 72%  | troubleshoot-workflow | keyword    | workflow

# View details on top result
$ python skill_finder_cli.py show testing-strategies

📋 Skill: testing-strategies

System: cross-ecosystem

Description:
Use when designing test suites, choosing testing approaches, or implementing
quality gates. Use when user asks about testing strategies, test organization,
property-based testing, or cross-ecosystem testing patterns.

Keywords: testing, unit tests, integration tests, property-based, pytest,
hypothesis, coverage, quality gates

Related Skills:
  • manage-coverage (REQUIRED)
  • run-quality-checks (RELATED)

Referenced By: orchestrate-workflow, troubleshoot-workflow
```

### Example 2: Planning Learning Path

**Scenario:** You want to learn workflow orchestration but don't know where to start.

```bash
$ python skill_map_cli.py path orchestrate-workflow

📚 Shortest Path: configure-oneiric → resolve-components → orchestrate-workflow

# View prerequisites
$ python skill_map_cli.py prerequisites orchestrate-workflow

📋 Prerequisites for: orchestrate-workflow

Direct Prerequisites:
  • resolve-components

Transitive Prerequisites:
  • configure-oneiric
```

### Example 3: Visualizing Skill Ecosystem

**Scenario:** You want to see how skills relate across systems.

```bash
# Generate Mermaid graph
$ python skill_map_cli.py graph --format mermaid --output ecosystem.mmd

✓ Graph exported to ecosystem.mmd

# View the graph with mermaid-mcp
$ mermaid render ecosystem.mmd
```

### Example 4: Finding Orphaned Skills

**Scenario:** You want to identify skills that aren't connected to others.

```bash
$ python skill_map_cli.py orphans

🔍 Orphan Skills (1)

Skill         | System          | Description
--------------|-----------------|--------------------------
isolated-skill| cross-ecosystem | This skill has no relationships
```

### Example 5: Understanding System Architecture

**Scenario:** You want to see which skills are most important.

```bash
$ python skill_map_cli.py central

🎯 Top 10 Central Skills

Rank | Skill                    | System          | PageRank | Description
------|--------------------------|-----------------|----------|--------------------------
1    | resolve-components      | oneiric         | 0.0834   | Component resolution...
2    | orchestrate-workflow    | mahavishnu      | 0.0721   | Guide workflow...
3    | manage-lifecycle        | oneiric         | 0.0658   | Manage component...
```

## Architecture

### Skill Finder

```
skill_finder_cli.py
├── indexer.py      # Build search index from skills
├── search.py       # Fuzzy search algorithms
├── formatters.py   # Rich console output
└── data/
    └── skill_index.json  # Pre-built search index
```

**Search Algorithm:**

- Exact name match: 100%
- Keyword match: 80-95%
- Symptom match: 70-90%
- Description match: 60-80%
- Name substring: 70-85%

### Skill Map

```
skill_map_cli.py
├── graph.py        # Build NetworkX directed graph
├── pathfinder.py   # BFS pathfinding, topological sort
├── exporters.py    # Mermaid, Graphviz, JSON export
└── visualizers.py # Graph analysis and metrics
```

**Graph Analysis:**

- PageRank centrality for importance
- Betweenness centrality for topics
- Bridge detection for critical connections
- Connected components for clusters

## Data Model

### Skill Metadata

```python
@dataclass
class SkillMetadata:
    name: str                           # Skill identifier
    description: str                    # Use when... description
    file_path: Path                     # Location of SKILL.md
    directory: Path                     # Parent directory
    system: str                         # mahavishnu, oneiric, etc.
    keywords: List[str]                 # Searchable keywords
    symptoms: List[str]                 # Symptom patterns
    use_cases: List[str]                # Use case patterns
    related_skills: List[RelatedSkill]  # Relationships to other skills
    referenced_by: List[str]             # Skills that reference this one
    word_count: int                      # Documentation length
    line_count: int                      # Documentation size
    has_examples: bool                   # Has code examples
    has_flowchart: bool                 # Has decision flowchart
```

### Search Result

```python
@dataclass
class SearchResult:
    skill_name: str          # Matching skill
    score: float             # Relevance score (0-1)
    match_type: str          # exact, keyword, symptom, description
    matched_terms: List[str] # Terms that matched
```

## Performance

### Skill Finder

- **Index build time:** ~500ms for 23 skills
- **Search time:** \<100ms for any query
- **Index size:** ~50KB JSON

### Skill Map

- **Graph build time:** ~400ms for 23 skills
- **Path finding:** \<50ms for BFS
- **Export time:** \<200ms for Mermaid/Graphviz

## Integration

### Pre-commit Hook

The `.pre-commit-config.yaml` automatically updates the search index when skill files change:

```yaml
repos:
  - repo: local
    hooks:
      - id: update-skill-index
        name: Update skill search index
        entry: python -c "from skill_finder import build_index, save_index; from pathlib import Path; index = build_index(Path('.')); save_index(index, Path('data/skill_index.json'))"
        language: system
        files: '(SKILL\.md|skills/.*\.md)$'
```

Install with:

```bash
pip install pre-commit
pre-commit install
```

### MCP Integration

Both tools can be exposed as MCP tools:

```python
@mcp.tool()
def search_skills(query: str, limit: int = 5) -> List[SearchResult]:
    """Search ecosystem skills by keyword or symptom."""
    from skill_finder import fuzzy_search, load_index
    index = load_index()
    return fuzzy_search(query, index, limit)

@mcp.tool()
def visualize_skill_graph(format: str = "mermaid") -> str:
    """Generate skill relationship graph."""
    from skill_map import build_graph, export_mermaid
    graph = build_graph(Path("/Users/les/.agents/skills"))
    return export_mermaid(graph)
```

## Testing

Run all tests:

```bash
# From tools directory
pytest tests/ -v

# Run specific test suites
pytest tests/test_skill_finder.py -v
pytest tests/test_skill_map.py -v

# With coverage
pytest --cov=skill_finder --cov=skill_map --cov-report=html
```

**Current Test Status:**

- Skill Finder: 30/30 tests passing ✓
- Skill Map: 29/29 tests passing ✓
- Total: 59/59 tests passing (100%)

## File Structure

```
/Users/les/.agents/skills/
├── skill_parser/           # Core parsing logic
│   ├── __init__.py
│   └── parser.py
├── skill_finder/           # Search and discovery
│   ├── __init__.py
│   ├── indexer.py
│   ├── search.py
│   └── formatters.py
├── skill_map/              # Graph visualization
│   ├── __init__.py
│   ├── graph.py
│   ├── pathfinder.py
│   ├── exporters.py
│   └── visualizers.py
├── tests/                  # Comprehensive tests
│   ├── test_skill_finder.py
│   └── test_skill_map.py
├── skill_finder_cli.py     # CLI entry points
├── skill_map_cli.py
├── data/
│   └── skill_index.json    # Auto-generated search index
└── .pre-commit-config.yaml # Auto-index on changes
```

## Contributing

When adding new skills:

1. Create skill in appropriate directory
2. Add proper YAML frontmatter with `name` and `description`
3. Include "Related Skills" section if applicable
4. Run tests to ensure parsing works
5. Pre-commit hook auto-updates index

## Future Enhancements

Potential improvements identified in the tooling plan:

1. **Web UI** - Interactive skill browser with visual graph
2. **AI-Powered Search** - Use embeddings for semantic similarity
3. **Skill Analytics** - Track which skills are used most
4. **Skill Recommender** - Suggest skills based on current context
5. **Integration Tests** - Verify all skill cross-references are valid
6. **Skill Diff** - Show changes between skill versions

## See Also

- WebSocket Analysis (`../../Projects/mahavishnu/docs/WEBSOCKET_ANALYSIS.md`) - Real-time communication infrastructure
- [Phase 1 Implementation](./PHASE1_IMPLEMENTATION.md) - Parser implementation details
- [Tooling Plan](./TOOLING_PLAN.md) - Original implementation plan

# Ecosystem Skills Tooling Plan

## Overview

Build two complementary tools to maximize the value of the 24 ecosystem skills:
1. **skill-finder** - Discovery and search
2. **skill-map** - Dependency mapping and visualization

## Tool 1: Skill Finder (`skill-finder`)

### Architecture

```
skill-finder/
├── __init__.py
├── cli.py              # Typer CLI interface
├── parser.py           # Parse skill files
├── indexer.py          # Build search index
├── search.py           # Fuzzy search algorithms
├── formatters.py       # Output formatting
└── data/
    └── index.json      # Pre-built search index
```

### Core Components

**Parser (`parser.py`)**
```python
@dataclass
class SkillMetadata:
    name: str
    description: str
    file_path: Path
    system: str  # mahavishnu, oneiric, crackerjack, etc.
    keywords: List[str]
    related_skills: List[str]

def parse_skill_file(skill_path: Path) -> SkillMetadata:
    """Parse SKILL.md and extract YAML frontmatter + keywords."""
    # Extract YAML frontmatter
    # Parse description for keywords
    # Extract "Related Skills" section
    # Determine system from directory structure or content
```

**Indexer (`indexer.py`)**
```python
@dataclass
class SearchIndex:
    skills: Dict[str, SkillMetadata]
    keyword_index: Dict[str, List[str]]  # keyword -> skill names
    system_index: Dict[str, List[str]]    # system -> skill names

def build_index(skills_dir: Path) -> SearchIndex:
    """Scan all skills and build searchable index."""
    # Recursively scan skills directory
    # Parse each SKILL.md file
    # Extract keywords from description (Use when...)
    # Index by system, keywords, and symptoms
    # Save to JSON for fast loading
```

**Search (`search.py`)**
```python
def search(query: str, index: SearchIndex) -> List[SearchResult]:
    """Fuzzy search across skill names, descriptions, keywords."""
    # Tokenize query
    # Search against:
    #   - Skill names (exact match, 100%)
    #   - Keywords (fuzzy match, 80-95%)
    #   - Descriptions (semantic match, 60-80%)
    #   - Symptoms (pattern match, 70-90%)
    # Rank by relevance score
    # Return top N results
```

**CLI (`cli.py`)**
```python
import typer

app = typer.Typer()

@app.command()
def search(
    query: str,
    limit: int = 5,
    format: str = "text"
):
    """Search skills by keyword, symptom, or task."""
    index = load_index()
    results = fuzzy_search(query, index, limit)
    print_results(results, format)

@app.command()
def list(system: Optional[str] = None):
    """List all skills, optionally filtered by system."""
    index = load_index()
    if system:
        skills = index.system_index.get(system, [])
    else:
        skills = list(index.skills.keys())
    print_skills(skills)

@app.command()
def show(skill_name: str):
    """Show detailed information about a skill."""
    index = load_index()
    skill = index.skills.get(skill_name)
    if skill:
        print_skill_detail(skill)
```

### Installation

```bash
# Install skill-finder
pip install -e .

# Or as part of this repo
pip install -e .[skills-tools]
```

## Tool 2: Skill Mapper (`skill-map`)

### Architecture

```
skill-map/
├── __init__.py
├── cli.py              # Typer CLI interface
├── parser.py           # Parse skill relationships
├── graph.py            # Build dependency graph
├── pathfinder.py       # Find learning paths
├── exporters.py        # Export to various formats
└── visualizers.py      # Generate visualizations
```

### Core Components

**Graph Builder (`graph.py`)**
```python
from typing import Dict, Set
import networkx as nx

@dataclass
class SkillGraph:
    graph: nx.DiGraph  # Directed graph of skill relationships
    skills: Dict[str, SkillMetadata]

def build_graph(skills_dir: Path) -> SkillGraph:
    """Build dependency graph from skill relationships."""
    # Create directed graph
    # Nodes = skills
    # Edges = "Related Skills" references
    # Edge attributes: relationship type (REQUIRED, RELATED, etc.)
    # Compute graph metrics (centrality, clusters)
```

**Path Finder (`pathfinder.py`)**
```python
def find_learning_path(graph: SkillGraph, target: str) -> List[str]:
    """Find recommended learning path to reach a skill."""
    # BFS from target to find all prerequisites
    # Topological sort for learning order
    # Return path as list of skill names
    # Example: ["configure-oneiric", "resolve-components", "orchestrate-workflow"]
```

**Exporters (`exporters.py`)**
```python
def export_mermaid(graph: SkillGraph) -> str:
    """Export graph as Mermaid diagram."""
    # Generate Mermaid flowchart syntax
    # Group by system with subgraphs
    # Return Mermaid source

def export_graphviz(graph: SkillGraph) -> str:
    """Export graph as Graphviz DOT format."""
    # Generate DOT syntax
    # Include cluster information
    # Return DOT source

def export_json(graph: SkillGraph) -> dict:
    """Export graph as JSON for web visualization."""
    # Node-link format
    # Include positions from layout algorithm
    # Return JSON dict
```

**Visualizers (`visualizers.py`)**
```python
def detect_clusters(graph: SkillGraph) -> Dict[str, Set[str]]:
    """Detect skill clusters by system or topic."""
    # Use community detection algorithms
    # Group by: mahavishnu, oneiric, crackerjack, etc.
    # Return cluster mapping

def find_orphans(graph: SkillGraph) -> List[str]:
    """Find skills with no incoming or outgoing edges."""
    # Find nodes with in-degree = 0 (no prerequisites)
    # Find nodes with out-degree = 0 (not referenced)
    # Return list of orphan skill names

def analyze_centrality(graph: SkillGraph) -> Dict[str, float]:
    """Calculate which skills are most central (important)."""
    # Compute PageRank, betweenness centrality
    # Identify hub skills (many references)
    # Return ranking by importance
```

**CLI (`cli.py`)**
```python
import typer

app = typer.Typer()

@app.command()
def graph(
    format: str = "mermaid",
    output: Optional[Path] = None
):
    """Generate dependency graph visualization."""
    graph = build_graph()
    if format == "mermaid":
        result = export_mermaid(graph)
    elif format == "graphviz":
        result = export_graphviz(graph)
    elif format == "json":
        result = export_json(graph)

    if output:
        output.write_text(result)
    else:
        typer.echo(result)

@app.command()
def path(target: str):
    """Show learning path to reach a skill."""
    graph = build_graph()
    learning_path = find_learning_path(graph, target)
    print_learning_path(learning_path)

@app.command()
def clusters():
    """Show skill clusters by system."""
    graph = build_graph()
    clusters = detect_clusters(graph)
    print_clusters(clusters)

@app.command()
def orphans():
    """Find unreferenced skills."""
    graph = build_graph()
    orphan_skills = find_orphans(graph)
    print_orphans(orphan_skills)

@app.command()
def central():
    """Show most central (important) skills."""
    graph = build_graph()
    centrality = analyze_centrality(graph)
    print_centrality_ranking(centrality)
```

## Implementation Phases

### Phase 1: Core Parser (Week 1)
- [ ] Implement skill metadata parser
- [ ] Extract YAML frontmatter
- [ ] Parse "Related Skills" sections
- [ ] Determine skill system
- [ ] Unit tests for parser

### Phase 2: Skill Finder (Week 1-2)
- [ ] Build search index
- [ ] Implement fuzzy search
- [ ] Create CLI interface
- [ ] Add formatters (text, JSON, table)
- [ ] Test with real skills

### Phase 3: Skill Mapper (Week 2)
- [ ] Build dependency graph with NetworkX
- [ ] Implement path finding
- [ ] Create exporters (Mermaid, Graphviz, JSON)
- [ ] Add cluster detection
- [ ] Visualize with mermaid-mcp

### Phase 4: Polish & Integration (Week 3)
- [ ] Add pre-commit hook to update index
- [ ] Create documentation
- [ ] Add examples to README
- [ ] Performance optimization
- [ ] Error handling

## Dependencies

```toml
[tool.poetry.dependencies]
python = "^3.11"
typer = {extras = ["all"], version = "^0.9.0"}
networkx = "^3.2"
rich = "^13.0.0"           # Beautiful CLI output
fuzzywuzzy = "^0.18.0"     # Fuzzy string matching
pyyaml = "^6.0"           # YAML parsing

[tool.poetry.scripts]
skill-finder = "skill_finder.cli:app"
skill-map = "skill_map.cli:app"
```

## Usage Examples

### Skill Discovery

```bash
# Find skill for flaky tests
$ skill-finder search "flaky tests"
🔍 Found 2 skills:

1. testing-strategies (98% relevance)
   Use when designing test suites, choosing testing approaches, or
   implementing quality gates. Use when user asks about testing
   strategies, test organization, property-based testing, or
   cross-ecosystem testing patterns.

   Keywords: testing, unit tests, integration tests, property-based,
   pytest, hypothesis, coverage, quality gates

2. manage-coverage (75% relevance)
   Use when enforcing test coverage minimums with Crackerjack. Use
   when user asks to set coverage ratchets, prevent coverage
   regression, or enforce monotonic improvement.

   Keywords: coverage, ratchet, crackerjack, testing, quality
```

### Dependency Mapping

```bash
# Show learning path
$ skill-map path orchestrate-workflow
📚 Learning path to orchestrate-workflow:

1. configure-oneiric (Layered configuration system)
   ↓
2. resolve-components (Component resolution and debugging)
   ↓
3. orchestrate-workflow (Guide workflow execution with adapters)

Estimated time: 45 minutes

# Generate visualization
$ skill-map graph --format mermaid
📊 Generated Mermaid graph:

graph TD
    configure-oneiric --> resolve-components
    resolve-components --> orchestrate-workflow
    resolve-components --> manage-lifecycle
    orchestrate-workflow --> troubleshoot-workflow

    subgraph Mahavishnu
        orchestrate-workflow
        manage-pools
        sweep-repositories
    end
```

## Success Metrics

- **Skill Finder**: <100ms search time, >90% relevance accuracy
- **Skill Mapper**: Generate full graph in <1s, support 100+ skills
- **Adoption**: Skills become discoverable without manual searching
- **Maintenance**: Automated index updates on skill changes

## Future Enhancements

1. **Web UI**: Visual skill browser with interactive graph
2. **AI-Powered Search**: Use embeddings for semantic search
3. **Skill Analytics**: Track which skills are used most
4. **Skill Recommender**: Suggest skills based on context
5. **Integration Tests**: Verify all skill cross-references are valid
6. **Skill Diff**: Show changes between skill versions

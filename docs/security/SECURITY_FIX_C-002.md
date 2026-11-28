# Security Finding: semgrep `use-defused-xml` on `xml.sax.saxutils` (C-002)

**Status**: RESOLVED (fixed — the import was removed)
**Rule**: `python.lang.security.use-defused-xml.use-defused-xml`
**Subject**: `mahavishnu/core/paths.py` — the `xml.sax.saxutils` import

Recorded under `.claude/skills/security-finding-gate/SKILL.md`. A verdict
without recorded evidence is a missed vulnerability; this file is that
evidence.

The rule cannot be satisfied by any import — `defusedxml` hardens
*parsers*, and this module has no parser (Step 3). So the finding was
resolved by **removing the import**, not by suppressing it: the module
now uses `html.escape`, which escapes exactly the three characters XML
text needs escaped (`&`, `<`, `>`) and produces byte-identical output to
`xml.sax.saxutils.escape` for the values this module substitutes. A
`nosemgrep` directive would have been the weaker answer — it would have
left the flagged import in place and the rule would keep firing on it.

## 0 TRUE POSITIVES, 1 FALSE POSITIVE

## Step 1 — The claim

1. **What the attacker controls** — the untrusted input. The finding is
   a *pattern* match on an import, not on a flow, so there is no attacker
   input to name. The values that reach the import's function are the
   operator's own `$HOME` and the repository root — `Path.home()` and
   `Path.cwd()` — resolved on the machine that renders the template.
2. **Where it enters** — `interpolate_launchd_paths(template, ...)` in
   `mahavishnu/core/paths.py`. The input is a tracked plist *template*
   read from the repo, and two token substitutions.
3. **What sensitive operation it reaches** — the sink is string
   concatenation into launchd plist XML text. The alleged operation is
   "XML parsing of attacker-controlled input", which is where the claim
   breaks down: no XML is parsed here.
4. **What the bug class is** — the rule's class is XXE (CWE-611), i.e.
   *entity expansion and external-entity resolution during parsing*.
5. **The trust boundary being crossed** — none. There is no parser and
   no untrusted document.
6. **What protections already exist** — not applicable; there is nothing
   to protect against, because the vulnerable operation does not occur.

## Step 2 — Verification path

**Standard.** One module, one known bug class, one flow to trace. The
flow was traced end to end: the only call sites of the imported function
are the two `str.replace()` calls in `interpolate_launchd_paths`.

## Step 3 — Adversarial check

The dismissal was argued against: *what would have to be true for this
finding to be real?*

- **That the module parses XML.** It does not.
  `xml.sax.saxutils` exposes `escape`, `unescape`, `quoteattr`,
  `prepare_input_source` and `XMLGenerator` — string and generator
  helpers. `saxutils` contains no parser; the parser in the `xml.sax`
  package lives in `xml.sax.expatreader`, which is not imported.
- **That `defusedxml` offers an equivalent that would fix the finding.**
  It does not. `defusedxml` hardens *parsers* (`ElementTree`,
  `minidom`, `expatbuilder`, `sax.make_parser`, `xmlrpc`); it ships no
  `saxutils` counterpart, so there is **no import that satisfies the
  rule** for a text-escaping helper.
- **That the escaping is unnecessary.** It is not: the values are
  substituted into plist XML text, and a path containing `&` or `<`
  would otherwise produce a malformed plist. The escape is the correct
  tool.

The finding does not survive all three questions — and Step 5 removes the
import that triggered it rather than leaving it in place under a
suppression.

## Step 4 — Evidence

| Evidence | Where |
|---|---|
| The only call sites are two `str.replace()` calls, both substituting into XML *text* | `mahavishnu/core/paths.py`, `interpolate_launchd_paths` |
| No parser is imported anywhere in the module or its package | `mahavishnu/core/paths.py` imported only `xml.sax.saxutils`, which contains no parser; it now imports only `html.escape` |
| `defusedxml` ships no `saxutils` counterpart | `defusedxml` exposes `ElementTree`, `minidom`, `expatbuilder`, `sax`, `xmlrpc` |
| The rule's own premise — "the native Python `xml` library is vulnerable to XXE" — is about parsing | semgrep `p/security-audit`, `use-defused-xml` |

## Step 5 — The fix

The import was removed rather than suppressed. `xml.sax.saxutils.escape`
was used only to escape `&`, `<` and `>` when substituting a filesystem
path into launchd plist XML *text*; `html.escape(value, quote=False)`
escapes exactly those three characters and nothing else, so the two
functions agree on every value this module passes them.

```python
from html import escape
...
escape(str(resolved_home), quote=False)
```

The equivalence was checked against a set of path-shaped and
adversarial inputs, not asserted: the outputs are byte-identical.

The rule cannot fire on the new form, because there is no `xml` import
left in the module to match. Nothing is suppressed, so nothing is
silenced — and the finding is closed by the code rather than by a
directive that would keep the flagged import in place.

## Follow-up

None. The finding was a rule-precision problem in the scanner
configuration, not a code defect, and it is now moot for this module:
the import it matched is gone. If the rule fires elsewhere in the
fleet, the same reasoning applies — a module that needs *text* escaping
rather than *parsing* has no `defusedxml` counterpart to switch to.

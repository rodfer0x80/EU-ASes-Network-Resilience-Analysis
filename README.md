# European AS-level Internet: structure and resilience

Final project for Advanced Network Analytics (ISCTE, 2026/27), by Rodrigo Ferreira and Filipe Fernandes.
The report is an IEEE conference-style paper: `report/report.pdf`.

We take the CAIDA map of business relationships between Autonomous Systems (ASes), keep the ASes registered in the
EU/EEA, the UK and Switzerland, and ask four questions: is there a heavy-tailed core–periphery structure, do the usual
centralities agree on which ASes matter, do communities follow countries, and, the main focus, how fast does the
network fall apart under random failures versus targeted attacks, on ASes and on links, with and without BGP's
routing rules. A fifth question measures how much transit comes from outside the region, and Portugal is a case study.

## Quick start

```bash
scripts/setup.sh         # once: creates .venv and installs requirements.txt
scripts/all.sh           # raw data -> graph -> analysis -> report/report.pdf (~8 min)
```

Or one step at a time:

| Script | What it does | Time |
|---|---|---|
| `scripts/setup.sh` | Creates `.venv` and installs `requirements.txt` | once |
| `scripts/build.sh` | `build_dataset.py` (raw files → `data/processed/`) then `check_dataset.py` | ~1 min |
| `scripts/analyse.sh` | `analysis.py`: every number, table and figure (`--quick` for a test run) | ~7 min |
| `scripts/make_report.sh` | `make_report.py` (template + `results.json` → `report/report.tex`), then compiles `report/report.pdf` with latexmk | ~10 s |
| `scripts/all.sh` | The three above, in order | ~8 min |
| `scripts/clean.sh` | Deletes generated results, figures and LaTeX build files, keeping `report/report.tex` (`--all` also deletes the processed graph) | – |

The shell scripts run from any directory and use `.venv` if it exists, otherwise `python3`.
Building the PDF needs a LaTeX install with `latexmk` (TeX Live is fine).

Seeds are fixed, so running the analysis again gives exactly the same `results/results.json`.

## Folder layout

```
data/raw/        inputs: CAIDA 20261001.as-rel2.txt.bz2, RIPE delegated-ripencc-extended-latest
data/external/   as_names.csv: names of the ASes quoted in the report (looked up on PeeringDB)
data/processed/  the graph (nodes.csv, edges.csv, graph.graphml, build_stats.json)
                 + node metrics for Gephi (nodes_metrics.csv, graph_metrics.gexf.gz)
scripts/         Python: build_dataset.py, check_dataset.py, analysis.py, make_report.py
                 report_template.tex: the report's prose, with placeholders for the numbers
                 shell helpers: setup.sh, build.sh, analyse.sh, make_report.sh, all.sh, clean.sh
results/         results.json (every number in the report) + CSV tables
figures/         fig01..fig13, numbered as in the report
report/          report.tex (single self-contained file), IEEEtran.cls, report.pdf
```

## The code

### `build_dataset.py`: from raw files to a graph

1. Reads the RIPE delegation file and maps every AS number to its country. Lines look like
   `registry|cc|asn|start|count|date|status`; a line covers `count` consecutive AS numbers, so ranges are expanded.
   Only `allocated`/`assigned` ASNs in `REGION` are kept.
2. Reads the CAIDA file (`AS1|AS2|rel|source`, `rel = -1` means AS1 is the provider of AS2, `rel = 0` is peering)
   and keeps the links with both ends in the region. Duplicates, self-loops and malformed lines are dropped; if a pair
   shows up as both p2c and p2p, p2c wins. The `source` field (`bgp`, `mlp` or both) is kept: `mlp` means CAIDA only
   inferred the peering from two ASes sharing an IXP route server.
3. Keeps the largest connected component (99.8% of the nodes) and writes:
   - `nodes.csv`: `Id, Label, country, degree, n_providers, n_customers, n_peers, org_id, org_name`
   - `edges.csv`: `Source, Target, Type, rel, src`. For p2c links `Source` is the provider and `Type = Directed`,
     peering is `Undirected`, so Gephi can import the mixed graph as is.
   - `graph.graphml` and `build_stats.json` (counts and provenance).

`REGION` is the EU27 + IS, LI, NO + GB, CH, AX, plus the RIPE code `EU`. `EU` is not a country but a pan-European
registration used by old carriers such as Tele2 and Vodafone; leaving it out silently removed them. The script also
accepts a CAIDA AS Organizations file (`*as-org2info*`) to fill the organisation columns. We didn't have it, so those
columns are empty.

### `check_dataset.py`: sanity check

Rebuilds the graph a second, independent way (a directed graph in NetworkX) and prints the node and edge counts, the
p2c/p2p split and the top-10 ASes by degree. It shares only the country list with `build_dataset.py`.

### `analysis.py`: the analysis

One function per step, run in this order by `main()`. Every result goes into one dictionary that is saved as
`results/results.json`.

| Step | Function | What it does | Report |
|---|---|---|---|
| 1 | `load` | Builds an igraph graph with `rel`, `src` and the provider/customer of each p2c link | 1.2 |
| 2 | `exploratory` | Degrees, power-law fits (`powerlaw`), distances, clustering, assortativity, k-cores (with and without `mlp`), degree-preserving null model (5 rewired graphs) | 2.2, Fig. 1–2, Table 1 |
| 3 | `centralities` | Degree, exact betweenness, closeness, PageRank, eigenvector, coreness, customer cone; Spearman and top-100 Jaccard between them | III-A, Fig. 3–4, Table II |
| 4 | `communities` | Louvain (10 seeds), Leiden and label propagation on the full, no-`mlp` and transit-only graphs; NMI/ARI against countries | III-B, Fig. 5, Table III |
| 5 | `outside_region` | Re-reads the raw CAIDA file to count each AS's providers, peers and customers outside the region | III-H, Fig. 12 |
| 6 | `robustness` | Node removal: random failures and 7 attack strategies, top-k damage, percolation theory (Molloy–Reed) against simulation, the same attack on 4 comparison graphs, articulation points | III-C/D/G, Fig. 7–8, Tables IV–V |
| 6b | `link_failures` | Link removal: random, by edge betweenness, peering first, transit first; route-server and peering outage scenarios | III-E, Fig. 9 |
| 6c | `policy_routing` | Share of AS pairs that can still route to each other along valley-free paths, under the same attacks | III-F, Fig. 10 |
| 7 | `country_graph` | Aggregates ASes by country (weighted graph, transit matrix) and removes one country at a time | III-B/G, Fig. 6, 11 |
| 8 | `portugal` | Case study of the 124 Portuguese ASes | III-I, Fig. 13 |
| – | `export` | `nodes_metrics.csv` and `graph_metrics.gexf.gz` with every metric, for Gephi | – |

A few implementation notes:

- **Edge direction.** igraph stores undirected edges with sorted endpoints, so `e.source` is *not* necessarily the
  provider. The provider and customer of each p2c link are kept in the `prov`/`cust` edge attributes and every
  direction-aware computation (customer cones, transit shares, valley-free routing, Portugal) uses those.
- **Customer cone** (`customer_cones`): number of ASes reachable from an AS by following provider→customer links,
  itself included. The p2c graph is acyclic in this snapshot.
- **Removal curves** (`lcc_curve`): instead of recomputing components after every removal, nodes are added back in
  reverse order with a union-find structure. A whole curve then costs one pass over the edges, which is what makes
  20 random runs and 7 strategies take seconds.
- **Link removal** (`lcc_edge_curve`): the same union-find trick with links instead of nodes.
- **Valley-free reachability** (`valley_free_graph`): BGP paths climb customer→provider, cross at most one peering
  link, then only go down. The function builds a directed graph with two copies of every AS (climbing / going down)
  whose ordinary paths are exactly the valley-free ones, so a plain search from an AS finds everything it can route
  to. Under attack it is estimated from one fixed sample of 500 source ASes (a removed source counts as reaching nobody); the intact value uses every AS.
- **Percolation theory**: κ = ⟨k²⟩/⟨k⟩ and f_c = 1 − 1/(κ − 1) per graph. The theory says when the giant component
  disappears, so the simulated curves are read at two points: where the giant component holds less than a tenth, and
  less than half, of the ASes still present.
- **Adaptive attacks.** `adaptive_degree_order` keeps a heap of current degrees. Exact betweenness after every
  removal would take hours, so `adaptive_betweenness_order` estimates it from 1,000 random sources and recomputes it
  every 43 removals, up to 20% of the nodes. The rest of that curve is not used.
- **Articulation points.** Each one is removed in turn and we record which ASes leave the giant component. The same
  sets give the single points of failure for Portugal.
- **Null models.** `Graph.rewire` (10 swaps per edge) keeps every node's degree. `Graph.Erdos_Renyi` keeps only the
  number of nodes and edges.

### Outputs

- `results/results.json`: every number quoted in the report, grouped by step.
- `results/top15_*.csv`, `articulation_points.csv`, `country_table.csv`, `transit_dependency_by_country.csv`,
  `portugal_ases.csv`: the tables behind the report, handy for checking or exploring.
- `figures/`: `fig01_degree_ccdf`, `fig02_kcore`, `fig03_centrality_agreement`, `fig04_degree_vs_betweenness`,
  `fig05_communities_vs_country`, `fig06_transit_matrix`, `fig07_robustness_strategies`, `fig08_robustness_variants`,
  `fig09_link_failures`, `fig10_valley_free`, `fig11_country_graph`, `fig12_transit_dependency`,
  `fig13_portugal_transit`.

### `make_report.py` and the LaTeX report

`report/report.tex` is the whole report in one file: text, numbers, tables and references. It only needs
`IEEEtran.cls` (included, and built into Overleaf) and the PNGs in `figures/` (loaded from `../figures/`). It compiles
with plain `pdflatex` run twice, no BibTeX needed.

It is generated, so that no number is ever copied by hand. The prose lives in `scripts/report_template.tex`, where
numbers are written as `\R{key}` and table rows as `\tablebody{name}`. `make_report.py` reads `results/results.json`,
formats every value (thousands separators, percentages, minus signs), substitutes them and writes `report/report.tex`.
If the template uses a key that `make_report.py` does not define, the script stops and names it.

- To change the text, edit `scripts/report_template.tex` and run `scripts/make_report.sh`.
- To quote a new number, add a key to the `V` dictionary in `make_report.py` and write `\R{your-key}` in the template.
- After re-running the analysis, `scripts/make_report.sh` updates every number in the report.
- If you edit `report/report.tex` directly (for example on Overleaf), remember that `make_report.sh` overwrites it.
  Copy the changes back into the template first.

### Gephi

Import `data/processed/nodes_metrics.csv` (as the Nodes table) and `data/processed/edges.csv` (as the Edges table)
with the spreadsheet importer, or open `graph_metrics.gexf.gz`. Gunzip it first if your Gephi version refuses
compressed files.

## Known limitations

CAIDA relationships are inferred, not observed. Peering is under-sampled and the `mlp` part is an assumption. We use
the country where an AS is registered, which is not always where it operates, and cutting at the region's border drops
about half of these ASes' links, including the big US carriers. Without the AS Organizations file, several ASes owned by
the same company count as independent networks. The report discusses each of these in Section III-J.

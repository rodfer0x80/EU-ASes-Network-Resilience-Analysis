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
./scripts/all.sh         # raw data -> graph -> analysis -> report/report.pdf (~10 min)
```

The first script you run creates a virtualenv in `./.venv` and installs `requirements.txt` into it (Python 3.10 or
newer). It does this again on its own whenever `requirements.txt` changes, so there is nothing to activate. Building
the PDF needs `pdflatex` with the IEEEtran class, which every full TeX Live install (and Overleaf) has.

Or one step at a time:

| Script | What it does | Time |
|---|---|---|
| `./scripts/setup.sh` | Creates or updates `.venv` (optional, the other scripts call it when needed) | ~15 s |
| `./scripts/build.sh` | `build_dataset.py` (raw files → `data/processed/`) then `check_dataset.py` | ~30 s |
| `./scripts/analyse.sh` | `analysis.py`: every number, table and figure (`--quick` for a smoke test) | ~7–10 min |
| `./scripts/make_report.sh` | `make_report.py` (refreshes the tables in `report/report.tex`, checks every number in the text), then `pdflatex` twice | ~10 s |
| `./scripts/check.sh` | Double-checks without changing anything: independent re-count of the dataset, and every number in the report against `results.json` | ~20 s |
| `./scripts/all.sh` | build, analyse, make_report, in that order | ~10 min |
| `./scripts/clean.sh` | Deletes results, figures, the PDF and LaTeX build files, keeping `report.tex` (`--all` also deletes the processed graph and `.venv`) | – |

The scripts work from any directory. Seeds are fixed, so running the analysis again gives exactly the same
`results/results.json`.

## How to double-check the results

1. `./scripts/check.sh` with the files as delivered. It should end with *all 157 numbers quoted in the text match
   results.json*.
2. Re-run everything from the raw data: `./scripts/clean.sh && ./scripts/all.sh`. The build prints the graph size
   (17,599 nodes and 203,806 edges in the largest component) and `check_dataset.py` recounts it independently. The
   analysis prints its main results step by step as it goes.
3. `make_report.sh` (called by `all.sh`) then compares the fresh `results.json` with the text. If anything changed it
   prints the key, the new value and the sentence it belongs to. The full list, with the value and the sentence of every
   number, is in `results/report_numbers.md`, which is the easiest way to check the report line by line.
4. To check a number by hand, find its key in `results/report_numbers.md`, look up how it is computed in the `V`
   dictionary of `scripts/make_report.py`, and follow it to the entry of `results/results.json` and the function of
   `scripts/analysis.py` that writes it (the table below says which function does what). The CSV files in `results/`
   hold the tables behind the report.

## Folder layout

```
data/raw/        inputs: CAIDA 20261001.as-rel2.txt.bz2, RIPE delegated-ripencc-extended-latest
data/external/   as_names.csv: names of the ASes quoted in the report (looked up on PeeringDB)
data/processed/  the graph (nodes.csv, edges.csv, graph.graphml, build_stats.json)
                 + node metrics for Gephi (nodes_metrics.csv, graph_metrics.gexf.gz)
scripts/         Python: build_dataset.py, check_dataset.py, analysis.py, make_report.py
                 report_numbers_index.json: which sentence of the report each number belongs to
                 shell helpers: setup.sh, build.sh, analyse.sh, make_report.sh, check.sh, all.sh, clean.sh
results/         results.json (every number in the report), report_numbers.md, CSV tables
figures/         fig01..fig13, numbered as in the report
report/          report.tex (the report, a single file you edit directly) and report.pdf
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
| 1 | `load` | Builds an igraph graph with `rel`, `src` and the provider/customer of each p2c link | I-B |
| 2 | `exploratory` | Degrees, power-law fits (`powerlaw`), distances, clustering, assortativity, k-cores (with and without `mlp`), degree-preserving null model (5 rewired graphs) | II-C, Fig. 1–2, Table I |
| 3 | `centralities` | Degree, exact betweenness, closeness, PageRank, eigenvector, coreness, customer cone; Spearman and top-100 Jaccard between them | III-A, Fig. 3–4, Table II |
| 4 | `communities` | Louvain (10 seeds), Leiden and label propagation on the full, no-`mlp` and transit-only graphs; NMI/ARI against countries | III-B, Fig. 5, Table III |
| 5 | `outside_region` | Re-reads the raw CAIDA file to count each AS's providers, peers and customers outside the region | III-H, Fig. 12 |
| 6 | `robustness` | Node removal: random failures and 7 attack strategies, top-k damage, percolation theory (Molloy–Reed) against simulation, the same attack on 4 comparison graphs, articulation points | III-C/D/G, Fig. 7–8, Tables IV–V |
| 6b | `link_failures` | Link removal: random, by edge betweenness, peering first, transit first; route-server and peering outage scenarios | III-E, Fig. 9 |
| 6c | `policy_routing` | Share of AS pairs that can still route to each other along valley-free paths, under the same attacks, and how many of the poorly reachable ASes have no provider in the region | III-F, Fig. 10 |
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

`report/report.tex` is the report, in one file, and you edit its text directly (in any editor or on Overleaf). It
needs only the IEEEtran class, which comes with TeX Live and Overleaf, and the PNGs in `figures/` (loaded from
`../figures/`, or from `figures/` next to the file if you upload both to Overleaf). Compile it with plain `pdflatex`
run twice. There is no BibTeX, as the references are written in the file.

`make_report.py` keeps the file in step with the results without ever touching the text:

- **Tables.** The rows of each table sit between `% BEGIN rows: <name>` and `% END rows: <name>` markers. The script
  recomputes them from `results/results.json` and replaces only what is between the markers, so leave those lines in
  place and edit the caption or header freely.
- **Numbers in the text.** These are plain text now. The script knows the current value of each one (the `V`
  dictionary) and which sentence it belongs to (`scripts/report_numbers_index.json`). It writes them all to
  `results/report_numbers.md` and warns about any value that no longer appears in `report.tex`, for example after
  re-running the analysis with different settings. If you reword a sentence and drop a number on purpose, delete its
  key from `report_numbers_index.json`. To track a new number, add it to `V` and to the index.
- `python scripts/make_report.py --check` only checks and changes nothing (`scripts/check.sh` runs it).

Floats are placed next to the text that cites them (`[!htb]` for column-wide ones). A full-width figure or table can
only go at the top of a later page, so those are defined a little before the text that cites them, and LaTeX keeps
all figures in numbering order. If you move text around and a figure drifts to the last page, move its
`\begin{figure*}` block a paragraph or two earlier.

### Gephi

Import `data/processed/nodes_metrics.csv` (as the Nodes table) and `data/processed/edges.csv` (as the Edges table)
with the spreadsheet importer, or open `graph_metrics.gexf.gz`. Gunzip it first if your Gephi version refuses
compressed files.

## Known limitations

CAIDA relationships are inferred, not observed. Peering is under-sampled and the `mlp` part is an assumption. We use
the country where an AS is registered, which is not always where it operates, and cutting at the region's border drops
about half of these ASes' links, including the big US carriers. Without the AS Organizations file, several ASes owned by
the same company count as independent networks. The report discusses each of these in Section III-J.

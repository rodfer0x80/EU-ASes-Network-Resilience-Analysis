#!/usr/bin/env python3
"""
Analysis of the EU/EEA+ AS-level graph built by build_dataset.py.

Every number and figure in the report comes out of this script. Seeds are
fixed, so re-running it gives the same results (~7 min on a laptop).

Usage (from the project folder):
    python3 scripts/analysis.py            # full run
    python3 scripts/analysis.py --quick    # fewer repetitions, for testing

Inputs:
    data/processed/nodes.csv, edges.csv          (from build_dataset.py)
    data/raw/*as-rel2.txt*                       (only for links that leave the region)
    data/raw/delegated-ripencc-extended-latest   (country of the ASes outside the region)
    data/external/as_names.csv                   (optional: names for the labels)

Outputs:
    results/results.json                  every number used in the report
    results/*.csv                         tables (top ASes, per-country stats, ...)
    figures/fig01..fig13*.png             the report figures, numbered as in the report
    data/processed/nodes_metrics.csv      node table with all metrics (Gephi: import as Nodes)
    data/processed/graph_metrics.gexf.gz  whole graph with metrics, for Gephi

Steps (same order as the report):
    1. load the graph
    2. exploratory analysis: degrees, clustering, assortativity, paths, k-cores, null model
    3. centralities and how much they agree
    4. communities vs countries
    5. transit bought from outside the region (needed by step 6)
    6. robustness: random failures vs targeted attacks on nodes, percolation theory,
       comparison graphs, articulation points
       6b. link failures (bond percolation) and outage scenarios
       6c. valley-free reachability: the same attacks under BGP's routing rule
    7. country-level graph
    8. Portugal (case study)

Needs: pip install python-igraph leidenalg powerlaw pandas numpy scipy matplotlib networkx
"""
import argparse, bz2, glob, gzip, heapq, json, os, random, time
from collections import Counter, defaultdict

import numpy as np
import pandas as pd
import igraph as ig
import leidenalg
import powerlaw
import networkx as nx
from scipy.stats import spearmanr
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))
RAW, PROC = os.path.join(ROOT, "data", "raw"), os.path.join(ROOT, "data", "processed")
RES, FIG = os.path.join(ROOT, "results"), os.path.join(ROOT, "figures")
SEED = 42

# Tier-1 "clique" from the header of the CAIDA file; replaced by the file's own list when present.
DEFAULT_CLIQUE = [174, 209, 286, 701, 1299, 2828, 2914, 3257, 3320, 3356, 3491, 5511,
                  6453, 6461, 6762, 6830, 7018, 12956]

# ------------------------------------------------------------------ plot style
# Categorical colours in a fixed order (colour-blind checked); grey = baseline / "other".
C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
GRAY, DARK = "#9c9c9c", "#191919"
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "axes.titlesize": 10, "axes.labelsize": 9,
    "legend.fontsize": 8, "xtick.labelsize": 8, "ytick.labelsize": 8,
    "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#666666",
    "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6,
    "lines.linewidth": 2, "figure.dpi": 110, "savefig.dpi": 200, "savefig.bbox": "tight",
    "legend.frameon": False,
})

NAMES = {}   # asn -> name, filled in main() from data/external/as_names.csv


# ------------------------------------------------------------------ helpers
def tic(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def savefig(fig, name):
    fig.savefig(os.path.join(FIG, name))
    plt.close(fig)
    print(f"  figure -> figures/{name}")


def open_any(path):
    if path.endswith(".bz2"):
        return bz2.open(path, "rt", encoding="utf-8", errors="replace")
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def newest(pattern):
    hits = sorted(glob.glob(os.path.join(RAW, pattern)))
    return hits[-1] if hits else None


def load_names():
    """Names of the ASes quoted in the report, looked up by hand on PeeringDB
    (the CAIDA AS Organizations file was not available)."""
    p = os.path.join(ROOT, "data", "external", "as_names.csv")
    return dict(pd.read_csv(p).values.tolist()) if os.path.exists(p) else {}


def asname(a, short=False):
    nm = NAMES.get(int(a), "")
    if short:
        nm = nm.split(" (")[0]
    return f"AS{a} {nm}".strip()


def lcc(h):
    """Largest connected component of h, as a new graph (attributes kept)."""
    return h.connected_components().giant()


def membership_of(values):
    """Category labels -> integer membership list (for modularity / NMI)."""
    codes = {v: i for i, v in enumerate(sorted(set(values)))}
    return [codes[v] for v in values]


def gini(x):
    x = np.sort(np.asarray(x, dtype=float))
    n = len(x)
    return (2 * np.arange(1, n + 1) - n - 1).dot(x) / (n * x.sum())


def compare(fit, alternatives):
    """Log-likelihood ratio test of the power law against other distributions
    (R < 0 means the alternative fits better; p says whether that is significant)."""
    return {o: dict(zip(("R", "p"), map(float, fit.distribution_compare("power_law", o, normalized_ratio=True))))
            for o in alternatives}


# ====================================================================== 1. load
def load():
    nodes = pd.read_csv(os.path.join(PROC, "nodes.csv"), keep_default_na=False)
    edges = pd.read_csv(os.path.join(PROC, "edges.csv"), keep_default_na=False)
    idx = {a: i for i, a in enumerate(nodes.Id)}
    g = ig.Graph(n=len(nodes), edges=list(zip(edges.Source.map(idx), edges.Target.map(idx))))
    g.vs["asn"] = nodes.Id.tolist()
    g.vs["country"] = nodes.country.tolist()
    g.es["rel"] = edges.rel.tolist()          # p2c or p2p
    g.es["src"] = edges.src.tolist()          # how CAIDA inferred it: bgp / mlp / bgp,mlp
    # igraph stores undirected edges with sorted endpoints, so e.source is NOT
    # necessarily the provider. Keep provider/customer vertex ids explicitly
    # (edges.csv has Source = provider for p2c links).
    g.es["prov"] = edges.Source.map(idx).where(edges.rel == "p2c", -1).astype(int).tolist()
    g.es["cust"] = edges.Target.map(idx).where(edges.rel == "p2c", -1).astype(int).tolist()
    return nodes, g


# ============================================================== 2. exploratory
def exploratory(nodes, g, out, quick):
    tic("2. exploratory analysis")
    n, m = g.vcount(), g.ecount()
    deg = np.array(g.degree())
    rel = Counter(g.es["rel"])
    src = Counter(zip(g.es["rel"], g.es["src"]))
    nc, npv, npe = nodes.n_customers.values, nodes.n_providers.values, nodes.n_peers.values

    r = {
        "nodes": n, "edges": m, "density": 2 * m / (n * (n - 1)),
        "mean_degree": deg.mean(), "median_degree": float(np.median(deg)), "max_degree": int(deg.max()),
        "edges_p2c": rel["p2c"], "edges_p2p": rel["p2p"], "share_p2p": rel["p2p"] / m,
        "edges_by_rel_src": {f"{a}|{b}": c for (a, b), c in src.most_common()},
        "share_p2p_mlp_only": src[("p2p", "mlp")] / rel["p2p"],
        "deg1_share": float((deg == 1).mean()), "deg_le2_share": float((deg <= 2).mean()),
        # place in the transit hierarchy, seen from inside the region
        "stubs_no_customers": int((nc == 0).sum()),
        "transit_with_customers": int((nc > 0).sum()),
        "no_regional_provider": int((npv == 0).sum()),
        "single_homed_regional": int((npv == 1).sum()),
        "share_nodes_without_peers": float((npe == 0).mean()),
    }

    # Share of each AS's links that are peering only inferred from IXP route servers ("mlp").
    mlp = np.zeros(n)
    for e in g.es.select(rel="p2p", src="mlp"):
        mlp[e.source] += 1
        mlp[e.target] += 1
    mlp_share = np.divide(mlp, deg, out=np.zeros(n), where=deg > 0)
    r["top50_degree_mean_mlp_share"] = float(mlp_share[np.argsort(-deg)[:50]].mean())

    # distances: exact, one BFS per node (~1 min)
    r["avg_path_length"] = g.average_path_length(directed=False)
    r["diameter"] = g.diameter(directed=False)
    r["path_length_hist"] = {int(b[0]): int(b[2]) for b in g.path_length_hist(directed=False).bins()}

    r["transitivity"] = g.transitivity_undirected()
    r["avg_local_clustering"] = g.transitivity_avglocal_undirected(mode="zero")
    r["assortativity_degree"] = g.assortativity_degree(directed=False)
    r["assortativity_country"] = g.assortativity_nominal(membership_of(g.vs["country"]), directed=False)

    # the two other views of the graph used throughout
    p2c = g.subgraph_edges(g.es.select(rel="p2c"), delete_vertices=True)
    bgp = g.subgraph_edges(g.es.select(src_ne="mlp"), delete_vertices=True)
    for name, h in (("p2c_only", p2c), ("bgp_only", bgp)):
        r[name] = {"nodes": h.vcount(), "edges": h.ecount(), "lcc_nodes": lcc(h).vcount(),
                   "components": len(h.connected_components())}

    # Degree distributions: power law or not? (Clauset-Shalizi-Newman method)
    fits = {}
    for col, x in (("degree", deg), ("n_customers", nc), ("n_peers", npe)):
        x = x[x > 0]
        f = powerlaw.Fit(x, discrete=True, verbose=False)
        fits[col] = {"alpha": f.power_law.alpha, "sigma": f.power_law.sigma, "xmin": float(f.xmin),
                     "KS_D": f.power_law.D, "n_tail": int((x >= f.xmin).sum()), "n": int(len(x)),
                     "compare": compare(f, ("lognormal", "truncated_power_law", "exponential"))}
    # For total degree the automatic search picks xmin = 1 (fits the whole distribution);
    # a second fit restricted to the tail is the one discussed in the report.
    x = deg[deg > 0]
    f = powerlaw.Fit(x, discrete=True, verbose=False, xmin=(5, 500))
    fits["degree_tail"] = {"alpha": f.power_law.alpha, "sigma": f.power_law.sigma, "xmin": float(f.xmin),
                           "n_tail": int((x >= f.xmin).sum()),
                           "compare": compare(f, ("lognormal", "truncated_power_law"))}
    r["powerlaw"] = fits

    # k-core decomposition, with and without the inferred (mlp) peering
    core = np.array(g.coreness())
    kmax = int(core.max())
    nucleus = np.where(core == kmax)[0]
    sub = g.induced_subgraph(nucleus.tolist())
    nuc_cc = Counter(g.vs[int(i)]["country"] for i in nucleus)
    bcore = np.array(bgp.coreness())
    bnuc = np.where(bcore == bcore.max())[0]
    r["kcore"] = {
        "k_max": kmax, "nucleus_size": int(len(nucleus)), "nucleus_density": sub.density(),
        "nucleus_share_mlp_only": sum(s == "mlp" for s in sub.es["src"]) / sub.ecount(),
        "nucleus_countries": dict(nuc_cc.most_common()),
        "share_nodes_core_1": float((core == 1).mean()),
        "nodes_core_ge_100": int((core >= 100).sum()),
        "p2c_only_kmax": int(max(p2c.coreness())),
        "bgp_only": {"k_max": int(bcore.max()), "nucleus_size": int(len(bnuc)),
                     "nucleus_density": bgp.induced_subgraph(bnuc.tolist()).density(),
                     "nucleus_countries": dict(Counter(bgp.vs[int(i)]["country"] for i in bnuc).most_common())},
    }

    # Null model: degree-preserving rewiring keeps every node's degree and randomises the rest.
    reps = 2 if quick else 5
    rng = np.random.default_rng(SEED)
    null = defaultdict(list)
    for k in range(reps):
        random.seed(SEED + k)                 # igraph uses Python's RNG
        h = g.copy()
        h.rewire(n=10 * m)
        null["transitivity"].append(h.transitivity_undirected())
        null["avg_local_clustering"].append(h.transitivity_avglocal_undirected(mode="zero"))
        null["assortativity_degree"].append(h.assortativity_degree(directed=False))
        null["assortativity_country"].append(h.assortativity_nominal(membership_of(h.vs["country"]), directed=False))
        null["k_max"].append(max(h.coreness()))
        d = np.array(h.distances(source=rng.choice(n, 500, replace=False).tolist()))
        null["avg_path_length_sampled"].append(float(d[np.isfinite(d) & (d > 0)].mean()))
        random.seed(SEED + k)
        null["louvain_Q"].append(h.community_multilevel().modularity)
    r["null_rewired"] = {k: {"mean": float(np.mean(v)), "sd": float(np.std(v, ddof=1)) if len(v) > 1 else 0.0}
                         for k, v in null.items()}
    out["exploratory"] = r

    # Figure 1: degree CCDF by type of relationship
    fig, ax = plt.subplots(figsize=(4.4, 3.3))
    for lab, x, col in (("Total degree", deg, C[0]), ("Peers (p2p)", npe, C[1]),
                        ("Customers (p2c)", nc, C[2]), ("Providers in region", npv, C[6])):
        x = np.sort(x[x > 0])
        u, cnt = np.unique(x, return_counts=True)
        ccdf = 1 - np.concatenate(([0], np.cumsum(cnt)[:-1])) / len(x)
        ax.loglog(u, ccdf, marker="o", ms=2.5, lw=1.2, color=col, label=f"{lab} (n={len(x):,})")
    fc = fits["n_customers"]
    xx = np.logspace(np.log10(fc["xmin"]), np.log10(nc.max()), 50)
    share_tail = fc["n_tail"] / (nc > 0).sum()
    ax.loglog(xx, share_tail * (xx / fc["xmin"]) ** (1 - fc["alpha"]), ls="--", lw=1.2, color=DARK,
              label=f"Power law fitted to customers\n(α={fc['alpha']:.2f}, k≥{fc['xmin']:.0f})")
    ax.set_xlabel("k")
    ax.set_ylabel("P(K ≥ k)")
    ax.legend(loc="lower left", fontsize=6.5)
    savefig(fig, "fig01_degree_ccdf.png")

    # Figure 2: k-shells and the countries in the nucleus
    shells = Counter(core.tolist())
    fig, axs = plt.subplots(1, 2, figsize=(7.4, 3.0), gridspec_kw={"width_ratios": [1.4, 1]})
    ks = np.array(sorted(shells))
    axs[0].plot(ks, [shells[k] for k in ks], ls="", marker="o", ms=3.5, color=C[0])
    axs[0].set_yscale("log")
    axs[0].set_xlabel("Core index k")
    axs[0].set_ylabel("ASes in the k-shell")
    axs[0].set_title(f"k-core decomposition (max k = {kmax})")
    axs[0].annotate(f"nucleus: {len(nucleus)} ASes\n(almost a clique)", (kmax, shells[kmax]), xytext=(-95, 40),
                    textcoords="offset points", fontsize=7.5, arrowprops=dict(arrowstyle="-", color="#666666", lw=0.8))
    top = nuc_cc.most_common(10)
    labs = [c for c, _ in top] + ["Other"]
    vals = [c for _, c in top] + [len(nucleus) - sum(c for _, c in top)]
    axs[1].barh(labs[::-1], vals[::-1], color=[GRAY] + [C[0]] * len(top), height=0.7)
    axs[1].set_xlabel("ASes")
    axs[1].set_title(f"Countries in the nucleus ({len(nucleus)} ASes)")
    axs[1].grid(axis="y", visible=False)
    fig.tight_layout()
    savefig(fig, "fig02_kcore.png")
    return core, mlp_share, p2c, bgp


# ============================================================= 3. centralities
def customer_cones(g):
    """Customer cone of each AS: itself plus every AS reachable by following
    provider->customer links inside the region (Luckie et al., 2013)."""
    d = ig.Graph(n=g.vcount(), edges=[(e["prov"], e["cust"]) for e in g.es.select(rel="p2c")], directed=True)
    cone = np.ones(g.vcount(), dtype=int)
    for v in np.where(np.array(d.outdegree()) > 0)[0]:
        cone[v] = len(d.subcomponent(int(v), mode="out"))
    return cone


def centralities(nodes, g, core, out):
    tic("3. centralities")
    n = g.vcount()
    M = pd.DataFrame({
        "asn": g.vs["asn"], "name": [NAMES.get(a, "") for a in g.vs["asn"]], "country": g.vs["country"],
        "degree": g.degree(),
        "betweenness": np.array(g.betweenness(directed=False)) / ((n - 1) * (n - 2) / 2),  # exact, ~45 s
        "closeness": g.closeness(normalized=True),
        "pagerank": g.pagerank(directed=False),
        "eigenvector": g.eigenvector_centrality(scale=True),
        "coreness": core,
        "customer_cone": customer_cones(g),
        "n_providers": nodes.n_providers.values, "n_customers": nodes.n_customers.values,
        "n_peers": nodes.n_peers.values,
    })
    cols = ["degree", "betweenness", "closeness", "pagerank", "eigenvector", "coreness", "customer_cone"]
    # Over all nodes, Spearman is dominated by the ~40% degree-1 ASes (tied on almost
    # everything), so the report uses the correlation over ASes with degree >= 10.
    big = M[M.degree >= 10]
    rho_all = spearmanr(M[cols].values).statistic
    rho_big = spearmanr(big[cols].values).statistic
    K = 100
    # ties (e.g. the 411 ASes sharing the top coreness) are broken by degree, not row order
    tops = {c: set(M.sort_values([c, "degree"], ascending=False).index[:K]) for c in cols}
    jac = {a: {b: len(tops[a] & tops[b]) / len(tops[a] | tops[b]) for b in cols} for a in cols}
    ranked = {c: M.sort_values([c, "degree"], ascending=False) for c in cols}
    for c in ("degree", "betweenness", "pagerank", "customer_cone"):
        ranked[c].head(15).to_csv(os.path.join(RES, f"top15_{c}.csv"), index=False)
    out["centrality"] = {
        "spearman_all": pd.DataFrame(rho_all, index=cols, columns=cols).round(3).to_dict(),
        "spearman_deg_ge10": pd.DataFrame(rho_big, index=cols, columns=cols).round(3).to_dict(),
        "n_deg_ge10": int(len(big)),
        "jaccard_top100": jac,
        "betweenness_gini": float(gini(M.betweenness)),
        "share_betweenness_top10": float(M.betweenness.nlargest(10).sum() / M.betweenness.sum()),
        "share_betweenness_top100": float(M.betweenness.nlargest(100).sum() / M.betweenness.sum()),
        "top15": {c: ranked[c].head(15)[["asn", "name", "country", "degree", "n_customers", "n_peers",
                                         "betweenness", "pagerank", "coreness", "customer_cone"]]
                  .round(6).to_dict(orient="records") for c in ("degree", "betweenness", "customer_cone")},
    }

    # Figure 3: agreement between centralities
    labels = {"degree": "Degree", "betweenness": "Betweenness", "closeness": "Closeness", "pagerank": "PageRank",
              "eigenvector": "Eigenvector", "coreness": "Coreness", "customer_cone": "Customer cone"}
    fig, axs = plt.subplots(1, 2, figsize=(8.6, 3.7))
    for ax, mat, title in ((axs[0], rho_big, "Spearman ρ (ASes with degree ≥ 10)"),
                           (axs[1], np.array([[jac[a][b] for b in cols] for a in cols]), f"Jaccard of the top-{K} sets")):
        ax.imshow(mat, vmin=0, vmax=1, cmap="Blues")
        ax.set_xticks(range(len(cols)), [labels[c] for c in cols], rotation=45, ha="right")
        ax.set_yticks(range(len(cols)), [labels[c] for c in cols])
        ax.grid(False)
        for i in range(len(cols)):
            for j in range(len(cols)):
                ax.text(j, i, f"{mat[i, j]:.2f}", ha="center", va="center", fontsize=7,
                        color="white" if mat[i, j] > 0.6 else DARK)
        ax.set_title(title)
    fig.tight_layout()
    savefig(fig, "fig03_centrality_agreement.png")

    # Figure 4: degree vs betweenness. The same degree can mean very different roles:
    # transit carriers (blue) sit far above peering-only ASes (grey) of the same degree.
    fig, ax = plt.subplots(figsize=(4.4, 3.3))
    t = M.n_customers > 0
    ax.scatter(M.degree[~t], M.betweenness[~t], s=3, color=GRAY, alpha=0.4, lw=0, label="No customers in region")
    ax.scatter(M.degree[t], M.betweenness[t], s=3, color=C[0], alpha=0.5, lw=0, label="Has customers (transit)")
    # a few named points, placed by hand so the labels do not collide
    for asn_, dx, dy in ((49544, -30, 14), (8220, -75, 12), (1299, -55, -26), (24940, 8, -22), (3320, -95, -6)):
        row = M[M.asn == asn_]
        if len(row):
            row = row.iloc[0]
            ax.annotate(asname(asn_, True), (row.degree, row.betweenness), xytext=(dx, dy), textcoords="offset points",
                        fontsize=6, arrowprops=dict(arrowstyle="-", color="#666666", lw=0.6))
    ax.annotate("peering nucleus", (410, 2e-6), xytext=(-70, -18), textcoords="offset points", fontsize=6,
                arrowprops=dict(arrowstyle="-", color="#666666", lw=0.6))
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_ylim(1e-7, 1)
    ax.set_xlabel("Degree")
    ax.set_ylabel("Betweenness (normalised)")
    ax.legend(loc="upper left", markerscale=3, fontsize=6.5)
    savefig(fig, "fig04_degree_vs_betweenness.png")
    return M


# ============================================================== 4. communities
def communities(g, p2c, bgp, out, quick):
    tic("4. communities")
    seeds = range(3 if quick else 10)
    res = {}

    def run_all(h, name):
        cm = membership_of(h.vs["country"])
        r = {"nodes": h.vcount(), "edges": h.ecount(), "Q_country_partition": h.modularity(cm)}
        rows, best = [], None
        for s in seeds:
            random.seed(SEED + s)
            p = h.community_multilevel()
            rows.append((p.modularity, len(p), ig.compare_communities(p.membership, cm, "nmi"),
                         ig.compare_communities(p.membership, cm, "ari")))
            if best is None or p.modularity > best.modularity:
                best = p
        a = np.array(rows)
        r["louvain"] = {"Q_mean": a[:, 0].mean(), "Q_sd": a[:, 0].std(ddof=1), "n_comm_mean": a[:, 1].mean(),
                        "NMI_mean": a[:, 2].mean(), "ARI_mean": a[:, 3].mean(),
                        "n_comm_ge_100": sum(s_ >= 100 for s_ in best.sizes())}
        a = np.array([(p.modularity, len(p), ig.compare_communities(p.membership, cm, "nmi"))
                      for p in (leidenalg.find_partition(h, leidenalg.ModularityVertexPartition, seed=SEED + s)
                                for s in seeds)])
        r["leiden"] = {"Q_mean": a[:, 0].mean(), "n_comm_mean": a[:, 1].mean(), "NMI_mean": a[:, 2].mean()}
        random.seed(SEED)
        lp = h.community_label_propagation()
        r["label_propagation"] = {"Q": lp.modularity, "n_comm": len(lp),
                                  "largest_comm_share": max(lp.sizes()) / h.vcount(),
                                  "NMI": ig.compare_communities(lp.membership, cm, "nmi")}
        # purity: share of ASes whose community's most common country is their own
        cc, mem = np.array(h.vs["country"]), np.array(best.membership)
        dom = {k: Counter(cc[mem == k]).most_common(1)[0][0] for k in set(best.membership)}
        r["purity"] = float(np.mean([dom[k] == c for k, c in zip(mem, cc)]))
        r["top_communities"] = []
        for k in np.argsort(-np.array(best.sizes()))[:12]:
            cnt = Counter(cc[mem == k])
            r["top_communities"].append({"size": int(best.sizes()[k]), "n_countries": len(cnt),
                                         "countries": dict(cnt.most_common(4))})
        res[name] = r
        print(f"  {name}: Louvain Q={r['louvain']['Q_mean']:.3f} NMI={r['louvain']['NMI_mean']:.3f}")
        return best

    full_best = run_all(g, "full")
    run_all(lcc(bgp), "bgp_only")
    L = lcc(p2c)
    p2c_best = run_all(L, "p2c_only")
    out["communities"] = res

    # Figure 5: country make-up of the 12 largest communities
    def heat(h, part, ax, title):
        cc, mem = np.array(h.vs["country"]), np.array(part.membership)
        sizes = np.array(part.sizes())
        order = np.argsort(-sizes)[:12]
        countries = [c for c, _ in Counter(cc).most_common(14)]
        mat = np.zeros((len(order), len(countries) + 1))
        for i, k in enumerate(order):
            cnt = Counter(cc[mem == k])
            mat[i, :-1] = [cnt.get(c, 0) / sizes[k] for c in countries]
            mat[i, -1] = 1 - mat[i, :-1].sum()
        im = ax.imshow(mat, vmin=0, vmax=1, cmap="Blues", aspect="auto")
        ax.set_xticks(range(len(countries) + 1), countries + ["Other"], rotation=90)
        ax.set_yticks(range(len(order)), [f"C{i + 1} ({sizes[k]})" for i, k in enumerate(order)])
        ax.grid(False)
        ax.set_title(title)
        return im

    # wspace leaves room for the right panel's row labels (C1 (2066), ...) between the two heatmaps
    fig, axs = plt.subplots(1, 2, figsize=(10.0, 4.0), gridspec_kw={"wspace": 0.42})
    heat(g, full_best, axs[0], "Louvain on the full graph")
    im = heat(L, p2c_best, axs[1], "Louvain on transit links only (p2c)")
    fig.colorbar(im, ax=axs, shrink=0.8, label="Share of the community")
    savefig(fig, "fig05_communities_vs_country.png")
    return full_best


# ====================================================== 5. outside the region
def read_all_delegations(path):
    cc = {}
    with open_any(path) as f:
        for line in f:
            p = line.rstrip("\n").split("|")
            if len(p) >= 7 and p[2] == "asn" and p[6] in ("allocated", "assigned"):
                for a in range(int(p[3]), int(p[3]) + int(p[4])):
                    cc[a] = p[1]
    return cc


def outside_region(g, M, out):
    """Goes back to the raw CAIDA file to count, for every AS in the graph, its
    providers, peers and customers OUTSIDE the region. Adds columns to M."""
    tic("5. transit from outside the region")
    deleg = read_all_delegations(newest("delegated-ripencc-extended-latest*"))
    S = set(g.vs["asn"])
    ext_prov, ext_peer, ext_cust = defaultdict(list), Counter(), Counter()
    clique, n_cross = DEFAULT_CLIQUE, 0
    with open_any(newest("*as-rel2.txt*")) as f:
        for line in f:
            if line.startswith("# input clique:"):
                clique = [int(x) for x in line.split(":", 1)[1].split()]
            if line.startswith("#"):
                continue
            a, b, r = (int(x) for x in line.split("|")[:3])
            if (a in S) == (b in S):
                continue                      # both inside (already in the graph) or both outside
            n_cross += 1
            if r == -1 and b in S:
                ext_prov[b].append(a)         # outside provider a sells transit to b
            elif r == -1:
                ext_cust[a] += 1
            else:
                ext_peer[a if a in S else b] += 1

    asn = M.asn.values
    n_ext = np.array([len(ext_prov.get(a, [])) for a in asn])
    n_reg = M.n_providers.values
    M["ext_providers"] = n_ext
    M["ext_peers"] = [ext_peer.get(a, 0) for a in asn]
    M["ext_customers"] = [ext_cust.get(a, 0) for a in asn]
    M["transit_class"] = np.select([(n_reg == 0) & (n_ext == 0), n_ext == 0, n_reg == 0],
                                   ["no provider", "regional only", "external only"], "mixed")

    prov_count = Counter(p for lst in ext_prov.values() for p in lst)
    where = Counter(deleg.get(a, "outside RIPE") for a in prov_count.elements())
    per_cc = M.groupby("country").agg(n=("asn", "size"),
                                      any_ext=("ext_providers", lambda s: (s > 0).mean()),
                                      only_ext=("transit_class", lambda s: (s == "external only").mean()))
    per_cc.sort_values("n", ascending=False).to_csv(os.path.join(RES, "transit_dependency_by_country.csv"))
    multi = n_reg + n_ext >= 2
    out["outside"] = {
        "crossing_links": n_cross, "internal_links": g.ecount(),
        "share_links_internal": g.ecount() / (g.ecount() + n_cross),
        "classes": dict(Counter(M.transit_class)),
        "share_with_any_external_provider": float((n_ext > 0).mean()),
        "share_of_multihomed_with_external": float(((n_ext > 0) & multi).sum() / multi.sum()),
        "clique_in_graph": [a for a in clique if a in S],
        "clique_ripe_but_not_region": {a: deleg[a] for a in clique if a in deleg and a not in S},
        "external_provider_registry_share": {k: v / sum(where.values()) for k, v in where.most_common(4)},
        "top_external_providers": [{"asn": a, "name": NAMES.get(a, ""), "registry_country": deleg.get(a, "outside RIPE"),
                                    "european_customers": k} for a, k in prov_count.most_common(10)],
        "by_country": per_cc.round(4).reset_index().to_dict(orient="records"),
    }

    # Figure 12: where each country's ASes buy transit
    order = per_cc[per_cc.n >= 50].sort_values("n", ascending=False).index
    tab = pd.crosstab(M.country, M.transit_class, normalize="index").reindex(order)
    fig, ax = plt.subplots(figsize=(8.0, 3.4))
    bottom = np.zeros(len(tab))
    for cat, col in (("regional only", C[0]), ("mixed", C[2]), ("external only", C[1]), ("no provider", GRAY)):
        v = tab[cat].values if cat in tab else np.zeros(len(tab))
        ax.bar(tab.index, v, bottom=bottom, color=col, label=cat, width=0.75, edgecolor="white", linewidth=0.8)
        bottom += v
    ax.set_ylim(0, 1)
    ax.set_ylabel("Share of the country's ASes")
    ax.set_title("Where each AS's transit providers are (countries with ≥ 50 ASes)")
    ax.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    ax.grid(axis="x", visible=False)
    savefig(fig, "fig12_transit_dependency.png")
    return ext_prov


# =============================================================== 6. robustness
class CSR:
    """Compressed adjacency lists (neighbours of v are nbr[ptr[v]:ptr[v+1]])."""
    def __init__(self, n, edgelist):
        el = np.asarray(edgelist)
        both = np.vstack([el, el[:, ::-1]])
        order = np.argsort(both[:, 0], kind="stable")
        self.nbr = both[order, 1]
        self.ptr = np.searchsorted(both[order, 0], np.arange(n + 1))
        self.n = n


def lcc_curve(csr, order):
    """S[k] = size of the largest component after removing order[:k], as a fraction of n.
    Built backwards with union-find (add nodes in reverse order), so a whole curve
    costs one pass over the edges instead of one component search per step."""
    n = csr.n
    parent, size, active = list(range(n)), [1] * n, [False] * n
    nbr, ptr = csr.nbr.tolist(), csr.ptr.tolist()

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    S = np.zeros(n + 1)
    best = 0
    for k in range(n - 1, -1, -1):
        v = int(order[k])
        active[v] = True
        best = max(best, 1)
        rv = find(v)
        for j in range(ptr[v], ptr[v + 1]):
            w = nbr[j]
            if active[w]:
                rw = find(w)
                if rw != rv:
                    if size[rv] < size[rw]:
                        rv, rw = rw, rv
                    parent[rw] = rv
                    size[rv] += size[rw]
                    best = max(best, size[rv])
        S[k] = best
    return S / n


def static_order(score, tiebreak, rng):
    """Highest score first; ties broken by `tiebreak`, then at random."""
    return np.lexsort((rng.random(len(score)), -np.asarray(tiebreak), -np.asarray(score)))


def adaptive_degree_order(csr, rng):
    """Always remove the node with the highest degree in what is left of the graph."""
    deg = np.diff(csr.ptr).astype(int)
    jitter = rng.random(csr.n)
    heap = [(-deg[v], jitter[v], v) for v in range(csr.n)]
    heapq.heapify(heap)
    removed = np.zeros(csr.n, bool)
    order = []
    while heap:
        d, _, v = heapq.heappop(heap)
        if removed[v] or -d != deg[v]:
            continue                          # stale heap entry
        removed[v] = True
        order.append(v)
        for w in csr.nbr[csr.ptr[v]:csr.ptr[v + 1]]:
            if not removed[w]:
                deg[w] -= 1
                heapq.heappush(heap, (-deg[w], jitter[w], w))
    return np.array(order)


def adaptive_betweenness_order(g, frac, batch, samples, rng):
    """Remove the `batch` nodes with the highest betweenness, recompute, repeat until
    `frac` of the nodes are gone. Exact betweenness after every removal would take
    hours, so it is estimated from `samples` random source nodes. The rest of the
    order (never plotted) is filled by degree. Returns (order, number of adaptive steps)."""
    n = g.vcount()
    alive, h, order = np.arange(n), g.copy(), []
    while len(order) < frac * n:
        src = rng.choice(h.vcount(), min(samples, h.vcount()), replace=False).tolist()
        top = np.argsort(-np.array(h.betweenness(directed=False, sources=src)), kind="stable")[:batch]
        order.extend(alive[top].tolist())
        keep = np.setdiff1d(np.arange(h.vcount()), top)
        alive = alive[keep]
        h = h.induced_subgraph(keep.tolist())
    rest = np.setdiff1d(np.arange(n), order)
    rest = rest[np.argsort(-np.array(g.degree())[rest], kind="stable")]
    return np.concatenate([order, rest]).astype(int), len(order)


def robustness_index(S):
    """Schneider et al. (2011): R = (1/N) sum_{Q=1..N} s(Q). R = 0.5 is the maximum."""
    return float(np.nanmean(S[1:]))


def threshold(S, level):
    """Smallest fraction of removed nodes at which S drops below `level`."""
    hit = np.where(S < level)[0]
    return float(hit[0] / (len(S) - 1)) if len(hit) else None


def summarise(S):
    n = len(S) - 1
    return {"R": robustness_index(S), "f_50": threshold(S, 0.5), "f_10": threshold(S, 0.1),
            "S_at_1pct": float(S[int(0.01 * n)]), "S_at_5pct": float(S[int(0.05 * n)])}


def robustness(g, M, p2c, bgp, out, quick):
    tic("6. robustness")
    rng = np.random.default_rng(SEED)
    n = g.vcount()
    csr = CSR(n, g.get_edgelist())
    reps = 5 if quick else 20
    deg = M.degree.values
    curves = {}

    perms = [rng.permutation(n) for _ in range(reps)]
    rand = np.array([lcc_curve(csr, p) for p in perms])
    curves["random"] = rand.mean(0)
    # removal orders, kept so the routing-aware analysis can replay the same attacks
    orders = {"random": perms[0],
              "degree": static_order(deg, deg, rng),
              "degree_adaptive": adaptive_degree_order(csr, rng),
              "betweenness": static_order(M.betweenness.values, deg, rng),
              "pagerank": static_order(M.pagerank.values, deg, rng),
              "coreness": static_order(M.coreness.values, deg, rng),
              "customer_cone": static_order(M.customer_cone.values, deg, rng)}
    for k, o in orders.items():
        if k != "random":
            curves[k] = lcc_curve(csr, o)
    order, n_adaptive = adaptive_betweenness_order(g, 0.10 if quick else 0.20, batch=max(1, n // 400),
                                                   samples=300 if quick else 1000, rng=rng)
    S = lcc_curve(csr, order)
    S[n_adaptive + 1:] = np.nan               # only the adaptive part is meaningful
    curves["betweenness_adaptive"] = S

    summary = {k: summarise(v) for k, v in curves.items()}    # NaNs (not computed) never count as "below"
    summary["random"]["sd_R"] = float(np.std([robustness_index(s) for s in rand], ddof=1))
    summary["betweenness_adaptive"]["R"] = None    # curve only computed up to 20 %
    # Damage in absolute terms: ASes cut off from the giant component (not counting the
    # k removed ones) after removing the top-k ASes of each ranking.
    top_k = {k: {str(kk): int(round(n - kk - curves[k][kk] * n)) for kk in (1, 10, 50, 100)}
             for k in ("degree", "betweenness", "customer_cone", "pagerank")}

    # The adaptive degree attack and random failures on other graphs, to see where
    # the (lack of) robustness comes from.
    variants = {}
    for name, h in (("full", g), ("bgp_only", bgp), ("p2c_only", p2c),
                    ("rewired", None), ("erdos_renyi", None)):
        random.seed(SEED)
        if name == "rewired":
            h = g.copy()
            h.rewire(n=10 * g.ecount())
        elif name == "erdos_renyi":
            h = ig.Graph.Erdos_Renyi(n=n, m=g.ecount())
        h = lcc(h)
        cs = CSR(h.vcount(), h.get_edgelist())
        rnd = np.array([lcc_curve(cs, rng.permutation(h.vcount())) for _ in range(max(3, reps // 4))]).mean(0)
        att = lcc_curve(cs, adaptive_degree_order(cs, rng))
        # Percolation theory for random failures (Molloy-Reed / Cohen et al. 2000): the giant
        # component survives while kappa = <k^2>/<k> > 2, i.e. up to f_c = 1 - 1/(kappa - 1).
        d = np.array(h.degree(), dtype=float)
        kappa = (d ** 2).mean() / d.mean()
        # The theory says where the giant component disappears, not how big it is before
        # that. So we record two points of the simulated curve: where the giant component
        # holds less than half, and less than a tenth, of the ASes still present.
        f = np.arange(h.vcount() + 1) / h.vcount()
        rel = np.divide(rnd, 1 - f, out=np.zeros_like(rnd), where=f < 1)
        variants[name] = {"nodes": h.vcount(), "edges": h.ecount(), "random": rnd, "attack": att,
                          "kappa": kappa, "fc_theory": 1 - 1 / (kappa - 1),
                          "f_giant_half": threshold(rel, 0.5), "f_giant_tenth": threshold(rel, 0.1)}

    # Articulation points: single ASes whose loss cuts others off the giant component.
    # A cut-off AS may still reach the Internet through links that leave the region,
    # so we also count the cut-off ASes with no such link.
    has_ext = (M.ext_providers + M.ext_peers + M.ext_customers).values > 0
    asn = np.array(g.vs["asn"])
    cut_sets, rows = {}, []
    for v in g.articulation_points():
        h = g.copy()
        h.delete_vertices(v)
        comp = h.connected_components()
        lost = np.where(np.array(comp.membership) != np.argmax(comp.sizes()))[0]
        lost = lost + (lost >= v)             # h's vertex i is g's vertex i (i < v) or i + 1
        cut_sets[int(asn[v])] = asn[lost].tolist()
        rows.append((asn[v], NAMES.get(int(asn[v]), ""), g.vs[v]["country"], g.degree(v), len(lost),
                     int((~has_ext[lost]).sum())))
    cut = pd.DataFrame(rows, columns=["asn", "name", "country", "degree", "cut_off", "cut_off_no_external_link"]
                       ).sort_values("cut_off", ascending=False)
    cut.to_csv(os.path.join(RES, "articulation_points.csv"), index=False)

    out["robustness"] = {
        "strategies": summary,
        "variants": {k: {"nodes": v["nodes"], "edges": v["edges"],
                         "R_random": robustness_index(v["random"]), "R_attack": robustness_index(v["attack"]),
                         "f50_random": threshold(v["random"], 0.5), "f50_attack": threshold(v["attack"], 0.5),
                         "S_at_1pct_attack": float(v["attack"][int(0.01 * v["nodes"])]),
                         "kappa": v["kappa"], "fc_theory": v["fc_theory"],
                         "f_giant_half": v["f_giant_half"], "f_giant_tenth": v["f_giant_tenth"]}
                     for k, v in variants.items()},
        "top_k_cut_off": top_k,
        "articulation": {
            "n": len(cut), "share_nodes": len(cut) / n,
            "median_cut": float(cut.cut_off.median()), "n_cut_ge_10": int((cut.cut_off >= 10).sum()),
            "top10": cut.head(10).to_dict(orient="records"),
        },
    }

    # Figure 7: all strategies
    x = np.arange(n + 1) / n
    styles = [("random", f"Random failures (mean of {reps})", GRAY, "-"),
              ("degree", "Degree (static)", C[0], "-"), ("degree_adaptive", "Degree (adaptive)", C[0], "--"),
              ("betweenness", "Betweenness (static)", C[1], "-"), ("betweenness_adaptive", "Betweenness (adaptive)", C[1], "--"),
              ("pagerank", "PageRank", C[4], "-"), ("coreness", "Coreness", C[5], "-"), ("customer_cone", "Customer cone", C[6], "-")]
    sd = rand.std(0)
    fig, axs = plt.subplots(1, 2, figsize=(8.6, 3.5))
    for ax, xmax in ((axs[0], 1.0), (axs[1], 0.10)):
        for key, lab, col, ls in styles:
            ax.plot(x, curves[key], color=col, ls=ls, lw=1.5, label=lab)
        ax.fill_between(x, curves["random"] - 2 * sd, curves["random"] + 2 * sd, color=GRAY, alpha=0.3, lw=0)
        ax.set_xlim(0, xmax)
        ax.set_ylim(0, 1.02)
        ax.set_xlabel("Fraction of ASes removed")
    axs[0].set_ylabel("Giant component (fraction of N)")
    axs[0].set_title("Full range")
    axs[1].set_title("First 10 %")
    handles, labs = axs[1].get_legend_handles_labels()
    fig.legend(handles, labs, loc="lower center", ncol=4, fontsize=7.5, bbox_to_anchor=(0.5, -0.12))
    fig.tight_layout()
    savefig(fig, "fig07_robustness_strategies.png")

    # Figure 8: same attack on other graphs
    fig, ax = plt.subplots(figsize=(4.4, 3.3))
    for key, lab, col in (("full", "Full graph", C[0]), ("bgp_only", "No inferred (mlp) peering", C[1]),
                          ("p2c_only", "Transit only (p2c)", C[2]), ("rewired", "Null: same degrees", C[6]),
                          ("erdos_renyi", "Null: Erdős–Rényi", GRAY)):
        v = variants[key]
        xv = np.arange(v["nodes"] + 1) / v["nodes"]
        ax.plot(xv, v["attack"], color=col, lw=1.6, label=lab)
        ax.plot(xv, v["random"], color=col, lw=1.0, ls=":")
    ax.plot([], [], color=DARK, ls=":", lw=1.0, label="(dotted = random failures)")
    ax.set_xlim(0, 0.3)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel("Fraction of ASes removed")
    ax.set_ylabel("Giant component (fraction of N)")
    ax.legend(loc="lower right", bbox_to_anchor=(1.0, 0.04), fontsize=6.5)
    savefig(fig, "fig08_robustness_variants.png")
    return cut_sets, orders


# ============================================================ 6b. link failures
def lcc_edge_curve(n, edges, order):
    """Like lcc_curve, but removing links instead of nodes: S[k] = largest component
    after removing the links edges[order[:k]], as a fraction of n."""
    parent, size = list(range(n)), [1] * n
    ends = edges[order[::-1]].tolist()

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    m = len(order)
    S = np.zeros(m + 1)
    best = 1
    S[m] = 1 / n
    for k, (a, b) in enumerate(ends):          # adding back link order[m-1-k]
        ra, rb = find(a), find(b)
        if ra != rb:
            if size[ra] < size[rb]:
                ra, rb = rb, ra
            parent[rb] = ra
            size[ra] += size[rb]
            best = max(best, size[ra])
        S[m - 1 - k] = best / n
    return S


def link_failures(g, out, quick):
    """Bond percolation: links fail at random, by edge betweenness, or by type
    (peering first vs transit first), plus two outage scenarios."""
    tic("6b. link failures")
    rng = np.random.default_rng(SEED)
    n, m = g.vcount(), g.ecount()
    edges = np.array(g.get_edgelist())
    rel = np.array(g.es["rel"])
    src = np.array(g.es["src"])
    reps = 3 if quick else 10
    curves = {"random": np.mean([lcc_edge_curve(n, edges, rng.permutation(m)) for _ in range(reps)], axis=0)}
    t = time.time()
    eb = np.array(g.edge_betweenness(directed=False))      # exact, ~1 min
    print(f"  edge betweenness ({time.time() - t:.0f}s)")
    curves["edge_betweenness"] = lcc_edge_curve(n, edges, np.argsort(-eb, kind="stable"))
    peer, trans = np.where(rel == "p2p")[0], np.where(rel == "p2c")[0]
    curves["peering_first"] = lcc_edge_curve(n, edges, np.concatenate([rng.permutation(peer), rng.permutation(trans)]))
    curves["transit_first"] = lcc_edge_curve(n, edges, np.concatenate([rng.permutation(trans), rng.permutation(peer)]))

    def giant_without(mask):
        h = g.subgraph_edges(np.where(~mask)[0].tolist(), delete_vertices=False)
        return lcc(h).vcount() / n

    x = np.arange(m + 1) / m
    out["link_failures"] = {
        "edges": m, "share_peering": len(peer) / m,
        "curves": {k: {"S_at_10pct": float(v[int(0.1 * m)]), "S_at_50pct": float(v[int(0.5 * m)]),
                       "f_50": threshold(v, 0.5)} for k, v in curves.items()},
        # scenarios: every route-server-only peering link down; all peering down; all transit down
        "S_without_mlp": giant_without(src == "mlp"),
        "S_without_peering": giant_without(rel == "p2p"),
        "S_without_transit": giant_without(rel == "p2c"),
        "top_edge_betweenness_share_p2c": float((rel[np.argsort(-eb)[:1000]] == "p2c").mean()),
    }

    # Figure 9
    fig, ax = plt.subplots(figsize=(4.4, 3.3))
    for key, lab, col, ls in (("random", f"Random links (mean of {reps})", GRAY, "-"),
                              ("edge_betweenness", "By edge betweenness", C[1], "-"),
                              ("peering_first", "Peering links first", C[2], "-"),
                              ("transit_first", "Transit links first", C[0], "-")):
        ax.plot(x, curves[key], color=col, ls=ls, lw=1.5, label=lab)
    ax.axvline(len(peer) / m, color=DARK, lw=0.6, ls=":")
    ax.text(len(peer) / m - 0.01, 0.92, "all peering\ngone", ha="right", fontsize=6.5, color="#444444")
    ax.axvline(len(trans) / m, color=DARK, lw=0.6, ls=":")
    ax.text(len(trans) / m + 0.01, 0.62, "all transit\ngone", ha="left", fontsize=6.5, color="#444444")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel("Fraction of links removed")
    ax.set_ylabel("Giant component (fraction of N)")
    ax.legend(loc="lower left", fontsize=6.5)
    savefig(fig, "fig09_link_failures.png")


# ============================================================ 6c. policy routing
def valley_free_graph(g, alive):
    """Directed 'state' graph whose paths are exactly the valley-free paths of g
    (Gao 2001): climb customer->provider any number of times, cross at most one
    peering link, then only go down provider->customer. Vertex v is 'still
    climbing' at v, vertex n+v is 'going down' at v. Only ASes in `alive` are used."""
    n = g.vcount()
    el = []
    for e in g.es:
        if e["rel"] == "p2c":
            p, c = e["prov"], e["cust"]
            if alive[p] and alive[c]:
                el += [(c, p), (n + p, n + c), (p, n + c)]    # up, down, turn at the top
        else:
            a, b = e.source, e.target
            if alive[a] and alive[b]:
                el += [(a, n + b), (b, n + a)]                # the single peering hop
    return ig.Graph(n=2 * n, edges=el, directed=True)


def vf_reach(V, s, n):
    """Number of ASes (other than s) that s can reach with a valley-free path."""
    states = np.array(V.subcomponent(int(s), mode="out"))
    return len(np.unique(states % n)) - 1


def policy_routing(g, orders, out, quick):
    """Connectivity is not reachability: BGP only uses valley-free paths. Measure
    the share of AS pairs that can still reach each other under that rule, intact
    and under the same attacks as before."""
    tic("6c. valley-free reachability")
    rng = np.random.default_rng(SEED)
    n = g.vcount()
    samples = 100 if quick else 500
    steps = [0, 0.005, 0.01, 0.02, 0.05, 0.10]
    # One fixed sample of source ASes for every strategy and step, so the curves are comparable.
    # A source that has been removed reaches nobody, which makes the estimate an unbiased share
    # of all ordered pairs of the original N ASes.
    sources = rng.choice(n, samples, replace=False)
    res = {}
    for name in ("random", "degree_adaptive", "betweenness", "customer_cone"):
        rows = []
        for f in steps:
            k = int(round(f * n))
            alive = np.ones(n, bool)
            alive[orders[name][:k]] = False
            idx = np.where(alive)[0]
            # plain connectivity: exact share of ordered pairs in the same component
            sizes = np.array(g.induced_subgraph(idx.tolist()).connected_components().sizes(), dtype=float)
            conn = (sizes * (sizes - 1)).sum() / (n * (n - 1))
            V = valley_free_graph(g, alive)
            reach = np.array([vf_reach(V, s, n) if alive[s] else 0 for s in sources])
            rows.append({"f": f, "connected_pairs": float(conn), "valley_free_pairs": float(reach.mean() / (n - 1))})
        res[name] = rows
        print(f"  {name}: valley-free {rows[0]['valley_free_pairs']:.3f} -> {rows[-1]['valley_free_pairs']:.3f}")

    # intact graph, exactly (every AS as a source, ~2 min), and the sample estimate without inferred peering
    alive = np.ones(n, bool)
    V = valley_free_graph(g, alive)
    t = time.time()
    reach = np.array([vf_reach(V, s, n) for s in (range(n) if not quick else sources)]) / (n - 1)
    print(f"  exact intact reachability ({time.time() - t:.0f}s)")
    nomlp = g.subgraph_edges(g.es.select(src_ne="mlp"), delete_vertices=False)
    Vb = valley_free_graph(nomlp, alive)
    reach_b = np.array([vf_reach(Vb, s, n) for s in sources]) / (n - 1)
    # Who are the poorly reachable ASes? Compare with the share of ASes that have no provider inside the region.
    no_prov = np.ones(n, bool)
    for e in g.es.select(rel="p2c"):
        no_prov[e["cust"]] = False
    low = reach < 0.9
    srcs = np.arange(n) if not quick else sources
    out["valley_free"] = {"steps": res, "samples": samples,
                          "intact_exact": float(reach.mean()), "intact_share_ases_below_90pct": float(low.mean()),
                          "intact_median": float(np.median(reach)), "no_mlp_sampled": float(reach_b.mean()),
                          "share_no_regional_provider": float(no_prov.mean()),
                          "below_90pct_share_no_regional_provider": float(no_prov[srcs][low].mean()) if low.any() else 0.0}

    # Figure 10
    fig, ax = plt.subplots(figsize=(4.4, 3.3))
    for key, lab, col in (("random", "Random", GRAY), ("degree_adaptive", "Degree (adaptive)", C[0]),
                          ("betweenness", "Betweenness", C[1]), ("customer_cone", "Customer cone", C[6])):
        xs = [r["f"] * 100 for r in res[key]]
        ax.plot(xs, [r["connected_pairs"] for r in res[key]], color=col, lw=1.0, ls=":", marker="o", ms=2.5)
        ax.plot(xs, [r["valley_free_pairs"] for r in res[key]], color=col, lw=1.6, marker="o", ms=3, label=lab)
    ax.plot([], [], color=DARK, ls=":", lw=1.0, label="(dotted = any path)")
    ax.set_xlabel("ASes removed (%)")
    ax.set_ylabel("Share of AS pairs that can reach each other")
    ax.set_ylim(0, 1.02)
    ax.legend(loc="center right", bbox_to_anchor=(1.0, 0.42), fontsize=6.5)
    savefig(fig, "fig10_valley_free.png")


# ============================================================ 7. country graph
# Approximate centroids (lon, lat), only used to place the countries in Figure 11.
GEO = {"AT": (14.5, 47.5), "BE": (4.5, 50.6), "BG": (25.3, 42.7), "HR": (16.0, 45.3), "CY": (33.2, 35.0),
       "CZ": (15.3, 49.8), "DK": (9.5, 56.0), "EE": (25.0, 58.7), "FI": (26.0, 62.5), "FR": (2.3, 46.6),
       "DE": (10.4, 51.1), "GR": (22.5, 39.3), "HU": (19.4, 47.2), "IE": (-8.0, 53.2), "IT": (12.5, 42.8),
       "LV": (24.6, 56.9), "LT": (23.9, 55.3), "LU": (6.1, 49.8), "MT": (14.4, 35.9), "NL": (5.3, 52.2),
       "PL": (19.4, 52.1), "PT": (-8.2, 39.6), "RO": (24.9, 45.9), "SK": (19.5, 48.7), "SI": (14.8, 46.1),
       "ES": (-3.7, 40.3), "SE": (16.0, 62.0), "IS": (-18.6, 64.9), "LI": (9.55, 47.15), "NO": (9.0, 61.0),
       "GB": (-2.0, 53.5), "CH": (8.2, 46.8), "AX": (20.0, 60.2), "EU": (-14.0, 47.0)}


def country_graph(g, out):
    tic("7. country-level graph")
    cc = np.array(g.vs["country"])
    countries = sorted(set(cc))
    W = defaultdict(Counter)                  # W[(a, b)][rel] = links between countries a <= b
    T = defaultdict(Counter)                  # T[customer country][provider country]
    for e in g.es:
        W[tuple(sorted((cc[e.source], cc[e.target])))][e["rel"]] += 1
        if e["rel"] == "p2c":
            T[cc[e["cust"]]][cc[e["prov"]]] += 1

    H = ig.Graph()
    H.add_vertices(countries)
    pairs = [(a, b) for (a, b) in W if a != b]
    H.add_edges([(countries.index(a), countries.index(b)) for a, b in pairs])
    H.es["weight"] = [sum(W[p].values()) for p in pairs]
    btw = dict(zip(countries, H.betweenness(weights=[1 / w for w in H.es["weight"]], directed=False)))
    sold = Counter()
    for cust, provs in T.items():
        for p, k in provs.items():
            if p != cust:
                sold[p] += k

    rows = []
    for c in countries:
        internal = sum(W[(c, c)].values())
        external = sum(sum(v.values()) for k, v in W.items() if c in k and k[0] != k[1])
        partners = Counter({(k[0] if k[1] == c else k[1]): sum(v.values()) for k, v in W.items() if c in k and k[0] != k[1]})
        # what if all ASes of country c disappear?
        h = g.induced_subgraph(np.where(cc != c)[0].tolist())
        giant = set(lcc(h).vs["asn"])
        pt_left = [a for a, x in zip(h.vs["asn"], h.vs["country"]) if x == "PT"]
        rows.append({"country": c, "n_ases": int((cc == c).sum()),
                     "share_links_domestic": internal / max(internal + external, 1),
                     "share_transit_domestic": T[c][c] / max(sum(T[c].values()), 1),
                     "transit_links_sold_abroad": sold[c],
                     "top_partner": partners.most_common(1)[0][0] if partners else "",
                     "betweenness_country_graph": btw[c],
                     "removal_disconnects": h.vcount() - len(giant),
                     "removal_pt_share_still_connected": np.mean([a in giant for a in pt_left]) if pt_left else None})
    CT = pd.DataFrame(rows).sort_values("n_ases", ascending=False)
    CT.to_csv(os.path.join(RES, "country_table.csv"), index=False)
    out["country"] = {
        "n_countries": len(countries), "edges": H.ecount(), "density": H.density(),
        "share_links_crossborder": sum(sum(v.values()) for k, v in W.items() if k[0] != k[1]) / g.ecount(),
        "share_p2c_crossborder": sum(v["p2c"] for k, v in W.items() if k[0] != k[1]) / sum(v["p2c"] for v in W.values()),
        "share_p2p_crossborder": sum(v["p2p"] for k, v in W.items() if k[0] != k[1]) / sum(v["p2p"] for v in W.values()),
        "top_pairs": [{"pair": f"{a}-{b}", "links": sum(W[(a, b)].values())}
                      for a, b in sorted(pairs, key=lambda p: -sum(W[p].values()))[:6]],
        "table": CT.round(4).to_dict(orient="records"),
    }

    # Figure 11: map-like drawing of the country graph
    fig, ax = plt.subplots(figsize=(5.0, 4.6))
    w = np.array(H.es["weight"])
    for e in H.es:
        if e["weight"] < np.quantile(w, 0.75):
            continue
        (x1, y1), (x2, y2) = GEO[countries[e.source]], GEO[countries[e.target]]
        ax.plot([x1, x2], [y1, y2], color=C[0], alpha=0.15 + 0.6 * e["weight"] / w.max(),
                lw=0.4 + 5 * e["weight"] / w.max(), zorder=1, solid_capstyle="round")
    sizes = CT.set_index("country").n_ases
    for c in countries:
        s = sizes[c]
        ax.scatter(*GEO[c], s=20 + 600 * s / sizes.max(), color=C[1] if c != "EU" else GRAY,
                   edgecolor="white", linewidth=1.0, zorder=3)
        ax.annotate(c if c != "EU" else "EU\n(pan-European)", GEO[c], ha="center", va="center", fontsize=7,
                    fontweight="bold", zorder=4, color=DARK, xytext=(0, 0 if s > 300 else 9), textcoords="offset points")
    for s, lab in ((100, "100 ASes"), (1000, "1,000 ASes")):
        ax.scatter([], [], s=20 + 600 * s / sizes.max(), color=C[1], label=lab)
    ax.legend(loc="lower right", labelspacing=1.5, borderpad=1)
    ax.set_aspect(1.4)
    ax.set_xlabel("Approx. longitude")
    ax.set_ylabel("Approx. latitude")
    ax.set_title("Links between countries (strongest 25 %; width = number of AS–AS links)")
    ax.grid(False)
    savefig(fig, "fig11_country_graph.png")

    # Figure 6: who sells transit to whom (rows = customer country, countries with >= 100 ASes)
    big = CT[CT.n_ases >= 100].country.tolist()
    provs = big + ["Other"]
    mat = np.zeros((len(big), len(provs)))
    for i, cu in enumerate(big):
        tot = sum(T[cu].values())
        for p, k in T[cu].items():
            mat[i, provs.index(p) if p in big else -1] += k / tot
    fig, ax = plt.subplots(figsize=(5.0, 4.4))
    im = ax.imshow(mat, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(len(provs)), provs, rotation=90, fontsize=7)
    ax.set_yticks(range(len(big)), big, fontsize=7)
    ax.set_xlabel("Provider's country")
    ax.set_ylabel("Customer's country")
    ax.grid(False)
    for i in range(len(big)):
        for j in range(len(provs)):
            if mat[i, j] >= 0.10:
                ax.text(j, i, f"{mat[i, j] * 100:.0f}", ha="center", va="center", fontsize=5,
                        color="white" if mat[i, j] > 0.55 else DARK)
    fig.colorbar(im, ax=ax, shrink=0.75, label="Share of the customer country's transit links")
    savefig(fig, "fig06_transit_matrix.png")

    return CT


# ================================================================= 8. Portugal
def portugal(g, M, cut_sets, ext_prov, out):
    tic("8. Portugal")
    cc = np.array(g.vs["country"])
    pt = np.where(cc == "PT")[0]
    pt_asn = set(M.asn.values[pt])
    P = M.iloc[pt]
    comps = g.induced_subgraph(pt.tolist()).connected_components()

    prov_cc = Counter(cc[e["prov"]] for e in g.es.select(rel="p2c") if cc[e["cust"]] == "PT")
    prov_cc["outside region"] = sum(len(ext_prov.get(a, [])) for a in pt_asn)
    ext = Counter(p for a in pt_asn for p in ext_prov.get(a, []))
    # single points of failure for Portuguese ASes, straight from the articulation-point analysis
    spof = sorted(({"asn": a, "name": NAMES.get(a, ""), "country": g.vs.find(asn=a)["country"],
                    "pt_ases_cut": sum(x in pt_asn for x in lost)} for a, lost in cut_sets.items()),
                  key=lambda d: -d["pt_ases_cut"])
    spof = [s for s in spof if s["pt_ases_cut"] > 0]
    P.sort_values("degree", ascending=False).to_csv(os.path.join(RES, "portugal_ases.csv"), index=False)
    out["portugal"] = {
        "n_ases": int(len(pt)), "share_of_graph": len(pt) / g.vcount(),
        "degree_median": float(P.degree.median()), "deg1_share": float((P.degree == 1).mean()),
        "internal_components": len(comps), "internal_isolated": int(sum(s == 1 for s in comps.sizes())),
        "provider_countries": dict(prov_cc.most_common()),
        "top_external_providers": {f"AS{a}": k for a, k in ext.most_common(3)},
        "with_external_provider": int((P.ext_providers > 0).sum()),
        "in_nucleus": P[P.coreness == P.coreness.max()].asn.tolist() if P.coreness.max() == M.coreness.max() else [],
        "single_points_of_failure": spof[:6],
        "top_by_degree": P.nlargest(5, "degree")[["asn", "name", "degree", "n_customers", "n_peers"]].to_dict(orient="records"),
    }

    # Figure 13: Portuguese ASes and their transit links (inside and outside the region)
    D = nx.DiGraph()
    D.add_nodes_from(pt_asn, kind="PT")
    for e in g.es.select(rel="p2c"):
        a, b = e["prov"], e["cust"]
        if "PT" in (cc[a], cc[b]):
            D.add_edge(g.vs[a]["asn"], g.vs[b]["asn"])
            D.nodes[g.vs[a]["asn"]]["kind"] = cc[a]
            D.nodes[g.vs[b]["asn"]]["kind"] = cc[b]
    for a in pt_asn:
        for p in ext_prov.get(a, []):
            D.add_edge(p, a)
            D.nodes[p]["kind"] = "outside"
    # draw the main connected piece only; the small pieces left out are Portuguese ASes
    # whose only visible transit link goes to a single foreign provider
    pieces = sorted(nx.weakly_connected_components(D), key=len, reverse=True)
    out["portugal"]["figure_pieces_left_out"] = len(pieces) - 1
    D = D.subgraph(pieces[0]).copy()
    kinds = Counter(d["kind"] for _, d in D.nodes(data=True) if d["kind"] not in ("PT", "outside"))
    main = [k for k, _ in kinds.most_common(4)]
    palette = {"PT": C[0], "outside": C[7], **dict(zip(main, [C[1], C[2], C[3], C[6]]))}
    pos = nx.kamada_kawai_layout(D.to_undirected())
    outdeg = dict(D.out_degree())
    fig, ax = plt.subplots(figsize=(5.0, 4.6))
    nx.draw_networkx_edges(D, pos, ax=ax, edge_color="#bbbbbb", width=0.5, arrows=False)
    for kind in ["other"] + main + ["outside", "PT"]:
        nodes_k = [u for u, d in D.nodes(data=True) if d["kind"] == kind or (kind == "other" and d["kind"] not in palette)]
        if nodes_k:
            nx.draw_networkx_nodes(D, pos, nodelist=nodes_k, ax=ax, node_size=[12 + 10 * outdeg[u] for u in nodes_k],
                                   node_color=palette.get(kind, GRAY), edgecolors="white", linewidths=0.5,
                                   node_shape="s" if kind == "outside" else "o")
    # label the main hubs; offsets set by hand so the labels do not collide
    offsets = {2860: (-45, 14), 15525: (45, 14), 12353: (0, -20), 3243: (0, 12), 9186: (40, 12),
               174: (35, -22), 6424: (-50, 10), 8220: (0, 12)}
    for u in sorted(D.nodes, key=lambda u: -outdeg[u])[:8]:
        ax.annotate(asname(u, True), pos[u], xytext=offsets.get(u, (0, 10)), textcoords="offset points", ha="center",
                    fontsize=6.5, bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.75))
    handles = [Line2D([], [], marker="o", ls="", color=palette["PT"], label="Portuguese AS"),
               *[Line2D([], [], marker="o", ls="", color=palette[k], label=f"AS in {k}") for k in main],
               Line2D([], [], marker="o", ls="", color=GRAY, label="AS in another region country"),
               Line2D([], [], marker="s", ls="", color=palette["outside"], label="Provider outside the region")]
    ax.legend(handles=handles, loc="lower left", fontsize=7)
    ax.set_axis_off()
    ax.set_title("Portuguese ASes and their transit links (size = number of customers)")
    savefig(fig, "fig13_portugal_transit.png")


# ==================================================================== exports
def export(g, M, comm):
    """Node table and GEXF with every metric, for Gephi."""
    M = M.assign(louvain_community=comm.membership)
    M.insert(0, "Label", "AS" + M.asn.astype(str))
    M.insert(0, "Id", M.asn)
    M.to_csv(os.path.join(PROC, "nodes_metrics.csv"), index=False)
    G = nx.Graph()
    for row in M.to_dict(orient="records"):
        G.add_node(int(row.pop("Id")), **{k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()})
    asn = g.vs["asn"]
    G.add_edges_from((asn[e.source], asn[e.target], {"rel": e["rel"], "src": e["src"]}) for e in g.es)
    nx.write_gexf(G, os.path.join(PROC, "graph_metrics.gexf.gz"))   # gzip: the plain file is ~60 MB
    print("  exported data/processed/nodes_metrics.csv and graph_metrics.gexf.gz")


def to_json(o):
    if isinstance(o, dict):
        return {str(k): to_json(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [to_json(v) for v in o]
    if isinstance(o, (np.integer, np.bool_)):
        return o.item()
    if isinstance(o, (np.floating, float)):
        return float(o) if np.isfinite(o) else None
    return o


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="fewer repetitions (for testing)")
    a = ap.parse_args()
    os.makedirs(RES, exist_ok=True)
    os.makedirs(FIG, exist_ok=True)
    NAMES.update(load_names())
    out = {"seed": SEED, "quick": a.quick}

    nodes, g = load()
    tic(f"1. loaded {g.vcount()} nodes, {g.ecount()} edges")
    core, mlp_share, p2c, bgp = exploratory(nodes, g, out, a.quick)
    M = centralities(nodes, g, core, out)
    M["mlp_share"] = mlp_share
    comm = communities(g, p2c, bgp, out, a.quick)
    ext_prov = outside_region(g, M, out)          # before robustness: it needs the external links
    cut_sets, orders = robustness(g, M, p2c, bgp, out, a.quick)
    link_failures(g, out, a.quick)
    policy_routing(g, orders, out, a.quick)
    country_graph(g, out)
    portugal(g, M, cut_sets, ext_prov, out)
    export(g, M, comm)
    with open(os.path.join(RES, "results.json"), "w", encoding="utf-8") as f:
        json.dump(to_json(out), f, indent=1, ensure_ascii=False)
    tic("done -> results/results.json")


if __name__ == "__main__":
    main()

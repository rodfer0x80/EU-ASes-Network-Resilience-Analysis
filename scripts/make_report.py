#!/usr/bin/env python3
"""
Keeps report/report.tex in step with results/results.json.

report/report.tex is written and edited by hand. This script never touches the
text. It only does three things:

1. Replaces the rows of each table between its "% BEGIN rows: <name>" and
   "% END rows: <name>" markers with rows computed from results.json.
2. Writes results/report_numbers.md, a list of every number quoted in the text,
   its current value in results.json, and the sentence it appears in.
3. Checks that each of those numbers still appears in report.tex with that value,
   and lists the ones that do not, so a re-run of the analysis can never leave a
   stale number in the text unnoticed.

The numbers are defined in V below (key -> formatted value). Which sentence each
key belongs to is recorded in scripts/report_numbers_index.json. If you reword a
sentence and drop a number on purpose, remove its key from that file.

Usage (from the project folder; scripts/make_report.sh also compiles the PDF):
    python3 scripts/make_report.py           # refresh tables, write numbers list, check
    python3 scripts/make_report.py --check   # only check, change nothing
"""
import json, os, re
import pandas as pd

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))
REPORT = os.path.join(ROOT, "report", "report.tex")
INDEX = os.path.join(ROOT, "scripts", "report_numbers_index.json")
NUMBERS_MD = os.path.join(ROOT, "results", "report_numbers.md")
R = json.load(open(os.path.join(ROOT, "results", "results.json"), encoding="utf-8"))
BS = json.load(open(os.path.join(ROOT, "data", "processed", "build_stats.json"), encoding="utf-8"))
NAMES = dict(pd.read_csv(os.path.join(ROOT, "data", "external", "as_names.csv")).values.tolist())


# ------------------------------------------------------------------ formatting
def tex(s):
    """Escape the LaTeX special characters that can appear in AS names."""
    return re.sub(r"([&%$#_{}])", r"\\\1", str(s))


def fi(x):                      # 17,599
    return f"{int(round(x)):,}"


def fd(x, k=2):                 # 0.44 / -0.32 (a real minus sign, in or out of math mode)
    s = f"{x:,.{k}f}"
    return s.replace("-", "\\ensuremath{-}")


def pc(x, k=0):                 # 22\%
    return fd(100 * x, k) + r"\%"


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def asn(a):
    nm = NAMES.get(int(a), "").split(" (")[0]
    return tex(f"AS{a} ({nm})" if nm else f"AS{a}")


def n_eu_asns():
    """Number of ASNs RIPE registers under the pan-European code "EU" (allocated/assigned)."""
    path = os.path.join(ROOT, "data", "raw", BS["deleg_file"])
    total = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            p = line.split("|")
            if len(p) >= 7 and p[1] == "EU" and p[2] == "asn" and p[6].strip() in ("allocated", "assigned"):
                total += int(p[4])
    return total


# ------------------------------------------------------------------ results shortcuts
E, CEN, COM, ROB, CTRY, OUTS, PT, LF, VF = (R[k] for k in ("exploratory", "centrality", "communities", "robustness",
                                                            "country", "outside", "portugal", "link_failures", "valley_free"))
NULL, K, PL = E["null_rewired"], E["kcore"], E["powerlaw"]
ST, VA, ART = ROB["strategies"], ROB["variants"], ROB["articulation"]
CT = pd.DataFrame(CTRY["table"]).set_index("country")
BYC = pd.DataFrame(OUTS["by_country"]).set_index("country")
cf, cb, cp = COM["full"], COM["bgp_only"], COM["p2c_only"]
sp, jac = CEN["spearman_deg_ge10"], CEN["jaccard_top100"]
hist = {int(k): v for k, v in E["path_length_hist"].items()}
n = E["nodes"]
region_nodes = int(BS["pipeline"][0].split(":")[1].split()[0])
n_eu = BS["countries"]["EU"]
top = CEN["top15"]
big = cf["top_communities"][0]
big_dom, big_dn = next(iter(big["countries"].items()))
art0 = ART["top10"][0]
pv = PT["provider_countries"]
pv_tot = sum(pv.values())
spof = {s["asn"]: s["pt_ases_cut"] for s in PT["single_points_of_failure"]}
ext = OUTS["top_external_providers"]
cone_rank = [x["asn"] for x in top["customer_cone"]]

V = {
    # data
    "asrel-file": tex(BS["asrel_file"]),
    "n-nodes": fi(n), "n-edges": fi(E["edges"]), "n-p2c": fi(E["edges_p2c"]), "n-p2p": fi(E["edges_p2p"]),
    "n-countries": fi(CTRY["n_countries"] - 1),
    "n-region-nodes": fi(region_nodes), "share-lcc": pc(n / region_nodes, 1),
    "n-eu-asns": fi(n_eu_asns()), "n-eu": fi(n_eu), "n-eu-dependent": fi(n - 17454 - n_eu),
    "share-mlp": pc(E["share_p2p_mlp_only"]), "n-mlp": fi(E["edges_by_rel_src"]["p2p|mlp"]),
    # degrees
    "median-deg": fi(E["median_degree"]), "max-deg": fi(E["max_degree"]),
    "share-deg1": pc(E["deg1_share"]), "share-stubs": pc(E["stubs_no_customers"] / n),
    "share-no-peers": pc(E["share_nodes_without_peers"]),
    "cust-xmin": fi(PL["n_customers"]["xmin"]), "cust-alpha": fd(PL["n_customers"]["alpha"]),
    "cust-sigma": fd(PL["n_customers"]["sigma"]), "cust-ln-p": fd(PL["n_customers"]["compare"]["lognormal"]["p"], 3),
    "deg-ln-R": fd(PL["degree_tail"]["compare"]["lognormal"]["R"], 1), "first-alpha": fd(PL["degree"]["alpha"]),
    # mixing and distances
    "assort-deg": fd(E["assortativity_degree"]), "transitivity-gain": pc(E["transitivity"] / NULL["transitivity"]["mean"] - 1),
    "assort-country": fd(E["assortativity_country"]), "null-assort-country": fd(NULL["assortativity_country"]["mean"]),
    "share-3-4-hops": pc((hist[3] + hist[4]) / sum(hist.values())),
    # k-core
    "share-core1": pc(K["share_nodes_core_1"]), "n-core100": fi(K["nodes_core_ge_100"]), "k-max": fi(K["k_max"]),
    "nucleus-size": fi(K["nucleus_size"]), "nucleus-density": fd(K["nucleus_density"], 4),
    "nucleus-gb": fi(K["nucleus_countries"]["GB"]), "nucleus-mlp": pc(K["nucleus_share_mlp_only"]),
    "bgp-k-max": fi(K["bgp_only"]["k_max"]), "bgp-nucleus-size": fi(K["bgp_only"]["nucleus_size"]),
    "p2c-k-max": fi(K["p2c_only_kmax"]),
    # centralities
    "n-deg10": fi(CEN["n_deg_ge10"]), "top50-mlp": pc(E["top50_degree_mean_mlp_share"], 1),
    "rho-peer-low": fd(sp["degree"]["closeness"]), "rho-peer-high": fd(sp["eigenvector"]["coreness"]),
    "rho-betw-cone": fd(sp["betweenness"]["customer_cone"]), "rho-cone-eig": fd(sp["customer_cone"]["eigenvector"]),
    "jac-deg-cone": fd(jac["degree"]["customer_cone"]),
    "arelion-cone": fi(top["customer_cone"][0]["customer_cone"]), "arelion-cone-share": pc(top["customer_cone"][0]["customer_cone"] / n),
    "betw-gini": fd(CEN["betweenness_gini"]), "betw-top10": pc(CEN["share_betweenness_top10"]),
    "meo-cone-rank": ordinal(cone_rank.index(8657) + 1) if 8657 in cone_rank else "a high",
    # communities
    "lp-largest": pc(cf["label_propagation"]["largest_comm_share"]), "lp-largest-bgp": pc(cb["label_propagation"]["largest_comm_share"]),
    "mod-full": fd(cf["louvain"]["Q_mean"]), "mod-null": fd(NULL["louvain_Q"]["mean"]), "nmi-full": fd(cf["louvain"]["NMI_mean"]),
    "big-comm-size": fi(big["size"]), "big-comm-countries": fi(big["n_countries"]), "big-comm-dom": big_dom,
    "big-comm-dom-share": pc(big_dn / big["size"]),
    "mod-transit": fd(cp["louvain"]["Q_mean"]), "nmi-transit": fd(cp["louvain"]["NMI_mean"]),
    "purity-transit": pc(cp["purity"]), "purity-full": pc(cf["purity"]),
    # robustness
    "rand-S1": pc(ST["random"]["S_at_1pct"], 1), "rand-f50": pc(ST["random"]["f_50"]),
    "betw-S1": pc(ST["betweenness"]["S_at_1pct"]), "betw-f50": pc(ST["betweenness"]["f_50"], 1),
    "abetw-S5": pc(ST["betweenness_adaptive"]["S_at_5pct"], 1), "deg-f50": pc(ST["degree"]["f_50"], 1),
    "core-f50": pc(ST["coreness"]["f_50"], 1),
    "er-f50": pc(VA["erdos_renyi"]["f50_attack"]), "rw-f50": pc(VA["rewired"]["f50_attack"], 1),
    "full-f50": pc(VA["full"]["f50_attack"], 1), "bgp-f50": pc(VA["bgp_only"]["f50_attack"], 1),
    "p2c-f50": pc(VA["p2c_only"]["f50_attack"], 1), "p2c-S1": pc(VA["p2c_only"]["S_at_1pct_attack"]),
    "n-art": fi(ART["n"]), "art-share": pc(ART["share_nodes"]), "art-median": fi(ART["median_cut"]),
    "art-ten": fi(ART["n_cut_ge_10"]), "art-worst": asn(art0["asn"]), "art-worst-cut": fi(art0["cut_off"]),
    "art-worst-saved": fi(art0["cut_off"] - art0["cut_off_no_external_link"]),
    # countries
    "ctry-edges": fi(CTRY["edges"]),
    "cross-peer": pc(CTRY["share_p2p_crossborder"]), "cross-transit": pc(CTRY["share_p2c_crossborder"]),
    "pair-1": CTRY["top_pairs"][0]["pair"], "pair-2": CTRY["top_pairs"][1]["pair"], "pair-3": CTRY["top_pairs"][2]["pair"],
    **{f"dom-{c.lower()}": pc(CT.loc[c, "share_transit_domestic"]) for c in ("PL", "RO", "SI", "EE", "CY", "IE")},
    **{f"sold-{c.lower()}": fi(CT.loc[c, "transit_links_sold_abroad"]) for c in ("SE", "GB", "DE")},
    "gb-removal": fi(CT.loc["GB", "removal_disconnects"]), "eu-removal": fi(CT.loc["EU", "removal_disconnects"]),
    # outside the region
    "n-cross": fi(OUTS["crossing_links"]), "n-internal": fi(OUTS["internal_links"]),
    "ext-share": pc(OUTS["share_with_any_external_provider"]), "ext-multi-share": pc(OUTS["share_of_multihomed_with_external"]),
    "n-ext-only": fi(OUTS["classes"]["external only"]),
    "ext-nonripe": pc(OUTS["external_provider_registry_share"]["outside RIPE"]),
    "ext-us": pc(OUTS["external_provider_registry_share"]["US"]),
    "cogent-n": fi(ext[0]["european_customers"]), "lumen-n": fi(ext[1]["european_customers"]), "gtt-n": fi(ext[2]["european_customers"]),
    "n-clique-in": fi(len(OUTS["clique_in_graph"])),
    **{f"ext-{c.lower()}": pc(BYC.loc[c, "any_ext"]) for c in ("GB", "RO")},
    # Portugal
    "pt-n": fi(PT["n_ases"]), "pt-share": pc(PT["share_of_graph"], 1), "pt-deg1": pc(PT["deg1_share"]),
    "pt-prov-tot": fi(pv_tot), "pt-prov-pt": fi(pv["PT"]), "pt-prov-pt-share": pc(pv["PT"] / pv_tot),
    "pt-prov-out": fi(pv["outside region"]), "pt-prov-eu": fi(pv_tot - pv["PT"] - pv["outside region"]),
    "pt-dom-links": pc(CT.loc["PT", "share_links_domestic"]),
    "pt-components": fi(PT["internal_components"]), "pt-isolated": fi(PT["internal_isolated"]),
    "spof-nos": fi(spof.get(2860, 0)), "spof-meo": fi(spof.get(15525, 0)), "spof-fccn": fi(spof.get(1930, 0)),
    "spof-meo2": fi(spof.get(3243, 0)), "spof-vodafone": fi(spof.get(12353, 0)),
    "pt-no-uk": pc(CT.loc["GB", "removal_pt_share_still_connected"]), "pt-pieces": fi(PT["figure_pieces_left_out"]),
}



# valley-free results at a given removal fraction
def vf_at(strategy, f):
    return next(r for r in VF["steps"][strategy] if abs(r["f"] - f) < 1e-9)


V.update({
    # top-k damage
    "top10-betw": fi(ROB["top_k_cut_off"]["betweenness"]["10"]),
    "top100-betw": fi(ROB["top_k_cut_off"]["betweenness"]["100"]),
    # percolation theory
    "kappa-full": fd(VA["full"]["kappa"], 0), "fc-theory-full": pc(VA["full"]["fc_theory"], 1),
    "half-full": pc(VA["full"]["f_giant_half"]), "tenth-full": pc(VA["full"]["f_giant_tenth"], 1),
    "half-er": pc(VA["erdos_renyi"]["f_giant_half"]), "tenth-er": pc(VA["erdos_renyi"]["f_giant_tenth"]),
    "fc-theory-er": pc(VA["erdos_renyi"]["fc_theory"]), "half-rw": pc(VA["rewired"]["f_giant_half"]),
    # link failures
    "share-peering": pc(LF["share_peering"]), "lf-rand-f50": pc(LF["curves"]["random"]["f_50"]),
    "lf-eb-f50": pc(LF["curves"]["edge_betweenness"]["f_50"]),
    "lf-no-peering": pc(LF["S_without_peering"], 1), "lf-no-transit": pc(LF["S_without_transit"]),
    "lf-no-mlp": pc(LF["S_without_mlp"], 2),
    # valley-free reachability
    "vf-samples": fi(VF["samples"]), "vf-intact": pc(VF["intact_exact"]), "vf-below90": pc(VF["intact_share_ases_below_90pct"]),
    "vf-below90-noprov": pc(VF["below_90pct_share_no_regional_provider"]), "share-noprov": pc(VF["share_no_regional_provider"]),
    "lf-tf-f50": pc(LF["curves"]["transit_first"]["f_50"]),
    "conn-betw-1": pc(vf_at("betweenness", 0.01)["connected_pairs"]),
    "vf-betw-1": pc(vf_at("betweenness", 0.01)["valley_free_pairs"]),
    "conn-cone-1": pc(vf_at("customer_cone", 0.01)["connected_pairs"]),
    "vf-cone-1": pc(vf_at("customer_cone", 0.01)["valley_free_pairs"]),
})


# ------------------------------------------------------------------ tables
def table_global():
    def nr(k, d=3):
        sd = NULL[k]["sd"]
        return f"{fd(NULL[k]['mean'], d)} $\\pm$ " + (fd(sd, d) if sd >= 0.5 * 10 ** -d else f"$<${fd(10 ** -d, d)}")
    rows = [
        ("Nodes / edges", f"{fi(n)} / {fi(E['edges'])}", "same"),
        ("Mean / median / max degree", f"{fd(E['mean_degree'], 1)} / {fi(E['median_degree'])} / {fi(E['max_degree'])}", "same"),
        ("ASes with degree 1", pc(E["deg1_share"], 1), "same"),
        ("Mean distance / diameter", f"{fd(E['avg_path_length'])} / {E['diameter']}", f"{fd(NULL['avg_path_length_sampled']['mean'])} (sampled)"),
        ("Transitivity", fd(E["transitivity"], 3), nr("transitivity")),
        ("Mean local clustering", fd(E["avg_local_clustering"], 3), nr("avg_local_clustering")),
        ("Degree assortativity", fd(E["assortativity_degree"], 3), nr("assortativity_degree")),
        ("Country assortativity", fd(E["assortativity_country"], 3), nr("assortativity_country")),
        ("Maximum k-core", fi(K["k_max"]), nr("k_max", 1)),
        ("Modularity (Louvain)", fd(cf["louvain"]["Q_mean"], 3), nr("louvain_Q")),
    ]
    return "\n".join(f"{a} & {b} & {c} \\\\" for a, b, c in rows)


def table_central(k=8):
    rows = []
    for i, (a, b, c) in enumerate(zip(top["degree"][:k], top["betweenness"][:k], top["customer_cone"][:k])):
        rows.append(f"{i + 1} & {asn(a['asn'])} & {a['country']} & {fi(a['degree'])} & "
                    f"{asn(b['asn'])} & {b['country']} & {fd(b['betweenness'], 3)} & "
                    f"{asn(c['asn'])} & {c['country']} & {fi(c['customer_cone'])} \\\\")
    return "\n".join(rows)


def table_communities():
    rows = []
    for name, c in (("Full", cf), ("No \\emph{mlp}", cb), ("Transit", cp)):
        lp = c["label_propagation"]
        rows += [f"{name} & Louvain & {fd(c['louvain']['Q_mean'], 3)} & {fd(c['louvain']['n_comm_mean'], 0)} & "
                 f"{fd(c['louvain']['NMI_mean'])} & {fd(c['louvain']['ARI_mean'])} & {fd(c['Q_country_partition'], 3)} \\\\",
                 f" & Leiden & {fd(c['leiden']['Q_mean'], 3)} & {fd(c['leiden']['n_comm_mean'], 0)} & {fd(c['leiden']['NMI_mean'])} & -- & \\\\",
                 f" & Label prop. & {fd(lp['Q'], 3)} & {fi(lp['n_comm'])} & {fd(lp['NMI'])} & -- & \\\\"]
        if c is not cp:
            rows.append("\\addlinespace")
    return "\n".join(rows)


def table_robustness():
    lab = [("random", "Random (20 runs)"), ("degree", "Degree (static)"), ("degree_adaptive", "Degree (adaptive)"),
           ("betweenness", "Betweenness (static)"), ("betweenness_adaptive", "Betweenness (adaptive)"),
           ("pagerank", "PageRank"), ("coreness", "Coreness"), ("customer_cone", "Customer cone")]
    return "\n".join(f"{l} & {fd(ST[k]['S_at_1pct'])} & {fd(ST[k]['S_at_5pct'])} & {pc(ST[k]['f_50'], 1)} & "
                     f"{pc(ST[k]['f_10'], 1)} & {fd(ST[k]['R'], 3) if ST[k]['R'] is not None else '--'} \\\\" for k, l in lab)


def table_percolation():
    lab = [("full", "Real network"), ("p2c_only", "Transit only"), ("rewired", "Null, same degrees"),
           ("erdos_renyi", "Erd\\H{o}s--R\\'enyi")]
    return "\n".join(f"{l} & {fd(VA[k]['kappa'], 1)} & {pc(VA[k]['fc_theory'], 1)} & {pc(VA[k]['f_giant_tenth'], 1)} & "
                     f"{pc(VA[k]['f_giant_half'], 1)} \\\\" for k, l in lab)


# ------------------------------------------------------------------ report.tex
ROWS = re.compile(r"(^% BEGIN rows: (\w+)[^\n]*\n)(.*?)(^% END rows: \2\b[^\n]*$)", re.S | re.M)


def all_tables():
    return {"tab_global": table_global(), "tab_central": table_central(), "tab_communities": table_communities(),
            "tab_robustness": table_robustness(), "tab_percolation": table_percolation()}


def refresh_tables(text, tables):
    """Replace the rows between each pair of markers. Returns the new text and the tables not found."""
    seen = set()

    def sub(m):
        name = m.group(2)
        if name not in tables:
            raise SystemExit(f"report.tex has rows for an unknown table '{name}'")
        seen.add(name)
        rows = "\n".join("    " + r for r in tables[name].split("\n"))   # indented like the table around them
        return m.group(1) + rows + "\n" + m.group(4)
    return ROWS.sub(sub, text), sorted(set(tables) - seen)


def plain(v):
    """A TeX-formatted number as it reads in the PDF."""
    return v.replace("\\ensuremath{-}", "-").replace("\\%", "%").replace("\\,", ",")


def check_numbers(text):
    """Compare every number of the index with the text (table rows excluded). Returns (rows, mismatches)."""
    index = json.load(open(INDEX, encoding="utf-8"))
    prose = ROWS.sub(lambda m: m.group(1) + m.group(4), text)
    rows, bad = [], []
    for key, where in index.items():
        if key not in V:
            bad.append((key, "(no longer defined in make_report.py)", where))
            continue
        ok = V[key] in prose
        rows.append((key, V[key], ok, where))
        if not ok:
            bad.append((key, V[key], where))
    return rows, bad


def write_numbers_md(rows):
    out = ["# Numbers quoted in report/report.tex", "",
           "Generated by scripts/make_report.py from results/results.json. "
           "\"In text\" says whether the value was found in report.tex. "
           "The sentence is the one the number was written in, with the number in [brackets].", "",
           "| key | value | in text | section | sentence |", "|---|---|---|---|---|"]
    for key, v, ok, w in rows:
        sentence = w["text"].replace("|", "\\|")
        out.append(f"| `{key}` | {plain(v)} | {'yes' if ok else '**NO**'} | {w['section']} | {sentence} |")
    with open(NUMBERS_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def main():
    import sys
    check_only = "--check" in sys.argv[1:]
    text = open(REPORT, encoding="utf-8").read()
    if not check_only:
        new, missing = refresh_tables(text, all_tables())
        for name in missing:
            print(f"warning: no '% BEGIN rows: {name}' / '% END rows: {name}' markers in report.tex, table not updated")
        if new != text:
            with open(REPORT, "w", encoding="utf-8") as f:
                f.write(new)
            print("report.tex: table rows updated from results.json")
        else:
            print("report.tex: table rows already up to date")
        text = new
    rows, bad = check_numbers(text)
    if not check_only:
        write_numbers_md(rows)
        print(f"wrote {os.path.relpath(NUMBERS_MD, ROOT)} ({len(rows)} numbers)")
    if not bad:
        print(f"all {len(rows)} numbers quoted in the text match results.json")
        return 0
    print(f"\n{len(bad)} number(s) in the text do not match results.json. Expected value, then the sentence:")
    for key, v, w in bad:
        print(f"  [{key}] {plain(v)}  ({w['section']})\n      {w['text']}")
    print("Fix the text, or, if you removed that number on purpose, delete its key from "
          "scripts/report_numbers_index.json.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

import calendar
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

USERNAME = os.environ.get("GITHUB_USERNAME", "Micheanl")
TOKEN = os.environ.get("ACCESS_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""

STATIC_PROFILE = {
    "location": "China",
    "languages": "Java, Kotlin, Rust",
    "ide": "Zed, IntelliJ IDEA, RustRover",
    "hobbies_software": "Vulkan, OpenGL, glTF, JVM",
    "hobbies_hardware": "Grand Piano, Mechanical Keyboards",
    "email": "micheanlcode@gmail.com",
    "website": f"https://github.com/{USERNAME}",
    "org": "https://github.com/RenderMesh",
}


def api_request(url, method="GET", body=None, retries=3):
    headers = {
        "User-Agent": f"{USERNAME}-profile-updater",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"

    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8")
                if resp.status == 202:
                    if attempt + 1 < retries:
                        time.sleep(2.0)
                        continue
                    return None
                return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as err:
            if err.code in (403, 429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(2.0 * (attempt + 1))
                continue
            if err.code in (404, 409, 422):
                return None
            raise
        except urllib.error.URLError:
            if attempt + 1 < retries:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
    return None


def graphql(query, variables=None):
    payload = {"query": query, "variables": variables or {}}
    res = api_request("https://api.github.com/graphql", method="POST", body=payload)
    if not res or "errors" in res:
        raise RuntimeError(f"GraphQL error: {res}")
    return res["data"]


def compute_uptime(created_date, today):
    years = today.year - created_date.year
    months = today.month - created_date.month
    days = today.day - created_date.day

    if days < 0:
        months -= 1
        prev_month = today.month - 1 or 12
        prev_year = today.year if today.month > 1 else today.year - 1
        days += calendar.monthrange(prev_year, prev_month)[1]

    if months < 0:
        years -= 1
        months += 12

    def plural(n, unit):
        return f"{n} {unit}" if n == 1 else f"{n} {unit}s"

    parts = []
    if years > 0:
        parts.append(plural(years, "year"))
    if months > 0 or years > 0:
        parts.append(plural(months, "month"))
    parts.append(plural(days, "day"))
    return ", ".join(parts)


def fetch_github_stats(login):
    rest_user = api_request(f"https://api.github.com/users/{urllib.parse.quote(login)}")
    if not rest_user:
        raise RuntimeError(f"Failed to load REST user profile for {login}")

    created_iso = rest_user["created_at"]
    created_date = datetime.date.fromisoformat(created_iso[:10])
    tz_cn = datetime.timezone(datetime.timedelta(hours=8))
    today = datetime.datetime.now(tz_cn).date()

    gql_base = graphql(
        """
        query($login: String!) {
          user(login: $login) {
            name
            company
            issues { totalCount }
            pullRequests { totalCount }
            contributionsCollection {
              contributionYears
            }
            repositoriesContributedTo(first: 100, includeUserRepositories: true, contributionTypes: [COMMIT, PULL_REQUEST, ISSUE, REPOSITORY]) {
              nodes {
                nameWithOwner
              }
            }
          }
        }
        """,
        {"login": login},
    )["user"]

    owned_repos = []
    cursor = None
    while True:
        data = graphql(
            """
            query($login: String!, $cursor: String) {
              user(login: $login) {
                repositories(first: 100, ownerAffiliations: OWNER, after: $cursor) {
                  pageInfo { hasNextPage endCursor }
                  nodes {
                    nameWithOwner
                    stargazerCount
                    forkCount
                    isFork
                  }
                }
              }
            }
            """,
            {"login": login, "cursor": cursor},
        )["user"]["repositories"]
        owned_repos.extend(data["nodes"])
        if not data["pageInfo"]["hasNextPage"]:
            break
        cursor = data["pageInfo"]["endCursor"]

    total_stars = sum(r["stargazerCount"] for r in owned_repos)
    total_forks = sum(r["forkCount"] for r in owned_repos)

    years = gql_base["contributionsCollection"]["contributionYears"] or [today.year]
    total_commits = 0
    for yr in years:
        y_data = graphql(
            """
            query($login: String!, $from: DateTime!, $to: DateTime!) {
              user(login: $login) {
                contributionsCollection(from: $from, to: $to) {
                  totalCommitContributions
                  restrictedContributionsCount
                }
              }
            }
            """,
            {
                "login": login,
                "from": f"{yr}-01-01T00:00:00Z",
                "to": f"{yr}-12-31T23:59:59Z",
            },
        )["user"]["contributionsCollection"]
        total_commits += y_data["totalCommitContributions"] + y_data["restrictedContributionsCount"]

    profile_repo = f"{login}/{login}".lower()
    repo_set = set()
    for r in owned_repos:
        if r["nameWithOwner"].lower() != profile_repo and not r["isFork"]:
            repo_set.add(r["nameWithOwner"])
    for r in gql_base["repositoriesContributedTo"]["nodes"]:
        if r and r["nameWithOwner"].lower() != profile_repo:
            repo_set.add(r["nameWithOwner"])

    total_add = 0
    total_del = 0
    seen_shas = set()
    for repo in sorted(repo_set):
        page = 1
        while page <= 10:
            url = (
                f"https://api.github.com/repos/{repo}/commits"
                f"?author={urllib.parse.quote(login)}&per_page=100&page={page}"
            )
            commits = api_request(url)
            if not commits or not isinstance(commits, list):
                break
            for item in commits:
                sha = item.get("sha")
                if not sha or sha in seen_shas:
                    continue
                seen_shas.add(sha)
                detail = api_request(f"https://api.github.com/repos/{repo}/commits/{sha}")
                if detail and isinstance(detail.get("stats"), dict):
                    total_add += int(detail["stats"].get("additions", 0))
                    total_del += int(detail["stats"].get("deletions", 0))
            if len(commits) < 100:
                break
            page += 1

    name = (rest_user.get("name") or gql_base.get("name") or login).strip()
    company = (rest_user.get("company") or gql_base.get("company") or "").strip()

    return {
        "login": login,
        "name": name,
        "location": STATIC_PROFILE["location"],
        "created": created_date.isoformat(),
        "uptime": compute_uptime(created_date, today),
        "company": company,
        "languages": STATIC_PROFILE["languages"],
        "ide": STATIC_PROFILE["ide"],
        "hobbies_software": STATIC_PROFILE["hobbies_software"],
        "hobbies_hardware": STATIC_PROFILE["hobbies_hardware"],
        "email": STATIC_PROFILE["email"],
        "website": STATIC_PROFILE["website"],
        "org": STATIC_PROFILE["org"],
        "repos": int(rest_user.get("public_repos", len(owned_repos))),
        "stars": total_stars,
        "following": int(rest_user.get("following", 0)),
        "followers": int(rest_user.get("followers", 0)),
        "commits": total_commits,
        "forks": total_forks,
        "issues": int(gql_base["issues"]["totalCount"]),
        "pull_requests": int(gql_base["pullRequests"]["totalCount"]),
        "loc_total": total_add - total_del,
        "loc_add": total_add,
        "loc_del": total_del,
    }


def build_svg(stats, mode="dark"):
    if mode == "dark":
        bg = "#0c0c0d"
        border = "#26262b"
        head = "#ffffff"
        key = "#c4c4cc"
        val = "#ffffff"
        dot_c = "#4e4e58"
        sep = "#787884"
        add_c = "#ffffff"
        del_c = "#b8b8c4"
    else:
        bg = "#fafafa"
        border = "#e2e2e6"
        head = "#09090b"
        key = "#4a4a54"
        val = "#09090b"
        dot_c = "#bcbcc6"
        sep = "#7a7a86"
        add_c = "#09090b"
        del_c = "#52525c"

    w_svg = 880
    h_svg = 516
    pad_x = 44
    line_w = 88

    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def fmt_kv(k, v, total=line_w):
        return "." * max(2, total - len(f". {k}: ") - len(f" {v}"))

    def fmt_two(k1, v1, k2, v2, left_w=43, total=line_w):
        d1 = max(2, left_w - len(f". {k1}: ") - len(f" {v1}"))
        rem = total - left_w - 3
        d2 = max(2, rem - len(f"{k2}: ") - len(f" {v2}"))
        return ("." * d1, "." * d2)

    info_items = [
        ("header", f"{stats['login'].lower()}@github"),
        ("kv", "Name", stats["name"]),
        ("kv", "Location", stats["location"]),
        ("kv", "Created", stats["created"]),
        ("kv", "Uptime", stats["uptime"]),
        ("kv", "Company", stats["company"]),
        ("blank",),
        ("kv", "Languages", stats["languages"]),
        ("kv", "IDE", stats["ide"]),
        ("blank",),
        ("kv", "Hobbies.Software", stats["hobbies_software"]),
        ("kv", "Hobbies.Hardware", stats["hobbies_hardware"]),
        ("blank",),
        ("section", "Contact"),
        ("kv", "Email", stats["email"]),
        ("kv", "Website", stats["website"]),
        ("kv", "Org", stats["org"]),
        ("blank",),
        ("section", "GitHub Stats"),
        ("two", "Repos", f"{stats['repos']:,}", "Stars", f"{stats['stars']:,}"),
        ("two", "Following", f"{stats['following']:,}", "Followers", f"{stats['followers']:,}"),
        ("two", "Commits", f"{stats['commits']:,}", "Forks", f"{stats['forks']:,}"),
        ("two", "Issues", f"{stats['issues']:,}", "Pull Requests", f"{stats['pull_requests']:,}"),
        ("loc", f"{stats['loc_total']:,}", f"{stats['loc_add']:,}++", f"{stats['loc_del']:,}--"),
    ]

    svg = [
        '<?xml version="1.0" encoding="utf-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_svg}px" height="{h_svg}px" viewBox="0 0 {w_svg} {h_svg}">',
        "<style>",
        "  @font-face {",
        "    src: local('Consolas'), local('Consolas Bold');",
        "    font-family: 'ConsolasFallback';",
        "    font-display: swap;",
        "    -webkit-size-adjust: 109%;",
        "    size-adjust: 109%;",
        "  }",
        "  text, tspan { white-space: pre; }",
        "  .mono { font-family: 'Source Code Pro', 'SFMono-Regular', 'ConsolasFallback', Consolas, 'Liberation Mono', 'DejaVu Sans Mono', Menlo, monospace; font-size: 15px; font-weight: 400; font-variant-ligatures: none; font-feature-settings: 'liga' 0, 'calt' 0; }",
        f"  .head {{ fill: {head}; font-weight: 700; }}",
        f"  .key {{ fill: {key}; }}",
        f"  .val {{ fill: {val}; }}",
        f"  .dot {{ fill: {dot_c}; }}",
        f"  .sep {{ fill: {sep}; }}",
        f"  .add {{ fill: {add_c}; }}",
        f"  .del {{ fill: {del_c}; }}",
        "</style>",
        f'<rect width="{w_svg}" height="{h_svg}" rx="12" fill="{bg}"/>',
        f'<rect x="0.75" y="0.75" width="{w_svg - 1.5}" height="{h_svg - 1.5}" rx="11.5" fill="none" stroke="{border}" stroke-width="1.2"/>',
    ]

    idy = 19.6
    iy0 = 38.0

    for idx, item in enumerate(info_items):
        y = round(iy0 + idx * idy, 1)
        kind = item[0]
        if kind == "header":
            title = item[1]
            dashes = "-" * max(2, line_w - len(title) - 1)
            svg.append(
                f'<text x="{pad_x}" y="{y}" class="mono" xml:space="preserve"><tspan class="head">{esc(title)}</tspan><tspan class="sep"> {dashes}</tspan></text>'
            )
        elif kind == "section":
            title = item[1]
            dashes = "-" * max(2, line_w - len(title) - 3)
            svg.append(
                f'<text x="{pad_x}" y="{y}" class="mono" xml:space="preserve"><tspan class="sep">- </tspan><tspan class="head">{esc(title)}</tspan><tspan class="sep"> {dashes}</tspan></text>'
            )
        elif kind == "blank":
            svg.append(
                f'<text x="{pad_x}" y="{y}" class="mono" xml:space="preserve"><tspan class="dot">.</tspan></text>'
            )
        elif kind == "kv":
            _, k, v = item
            dots = fmt_kv(k, v)
            svg.append(
                f'<text x="{pad_x}" y="{y}" class="mono" xml:space="preserve"><tspan class="dot">. </tspan><tspan class="key">{esc(k)}:</tspan><tspan class="dot"> {dots} </tspan><tspan class="val">{esc(v)}</tspan></text>'
            )
        elif kind == "two":
            _, k1, v1, k2, v2 = item
            d1, d2 = fmt_two(k1, v1, k2, v2)
            svg.append(
                f'<text x="{pad_x}" y="{y}" class="mono" xml:space="preserve"><tspan class="dot">. </tspan><tspan class="key">{esc(k1)}:</tspan><tspan class="dot"> {d1} </tspan><tspan class="val">{esc(v1)}</tspan><tspan class="sep"> | </tspan><tspan class="key">{esc(k2)}:</tspan><tspan class="dot"> {d2} </tspan><tspan class="val">{esc(v2)}</tspan></text>'
            )
        elif kind == "loc":
            _, total_loc, add_loc, del_loc = item
            plain_rhs = f" {total_loc} ( {add_loc}, {del_loc} )"
            plain_lhs = ". Lines of Code: "
            dots = "." * max(2, line_w - len(plain_lhs) - len(plain_rhs))
            svg.append(
                f'<text x="{pad_x}" y="{y}" class="mono" xml:space="preserve"><tspan class="dot">. </tspan><tspan class="key">Lines of Code:</tspan><tspan class="dot"> {dots} </tspan><tspan class="val">{esc(total_loc)}</tspan><tspan class="sep"> ( </tspan><tspan class="add">{esc(add_loc)}</tspan><tspan class="sep">, </tspan><tspan class="del">{esc(del_loc)}</tspan><tspan class="sep"> )</tspan></text>'
            )

    svg.append("</svg>")
    return "\n".join(svg) + "\n"


def main():
    if not TOKEN:
        print("ACCESS_TOKEN or GITHUB_TOKEN is required", file=sys.stderr)
        sys.exit(1)

    stats = fetch_github_stats(USERNAME)
    root = os.path.dirname(os.path.abspath(__file__))

    for mode in ("dark", "light"):
        out_path = os.path.join(root, f"{mode}_mode.svg")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(build_svg(stats, mode=mode))


if __name__ == "__main__":
    main()

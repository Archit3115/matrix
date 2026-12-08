"""Matrix file taxonomy: every node lands in one of a fixed list of classes.

A class is what a file *is* (Python source, a test, infrastructure, a finding, an
image ...), decided from the node's type first and then from its path, without
reading the file. The universe view uses the class as the cluster, and every
class has its own colour in both themes, so a folder reads at a glance: where the
code is, where the config is, which part is documentation, which part is the
knowledge base.

The list is static on purpose: the same file always lands in the same class, on
any machine, and colours never shuffle between builds. Add a class by appending to
CLASSES (never reorder: the index is the colour slot).

    classify(node_type, path)   -> class key
    index(key)                  -> slot (0 .. len(CLASSES) - 1)
    palette_css()               -> the CSS that gives every slot its colours
"""

from __future__ import annotations

import colorsys
import math
import os
import re

# (key, label). Order = colour slot; never reorder, only append before "other".
CLASSES = [
    ("python", "Python"),
    ("javascript", "JavaScript"),
    ("typescript", "TypeScript"),
    ("jvm", "Java / Kotlin / Scala"),
    ("go", "Go"),
    ("rust", "Rust"),
    ("cfamily", "C / C++"),
    ("dotnet", ".NET"),
    ("scripting", "Ruby / PHP / R / Lua"),
    ("shell", "Shell"),
    ("notebook", "Notebooks"),
    ("tests", "Tests"),
    ("web", "Web UI"),
    ("sql", "SQL & schema"),
    ("pipeline", "Pipelines"),
    ("config", "Config"),
    ("infra", "Infrastructure"),
    ("build", "Build & deps"),
    ("tabular", "Tabular data"),
    ("documents", "Office & PDF"),
    ("media", "Images & media"),
    ("archive", "Archives & binaries"),
    ("docs", "Docs"),
    ("specs", "Specs & design"),
    ("claims", "Findings"),
    ("memory", "Memory"),
    ("references", "References"),
    ("folders", "Folders"),
    ("other", "Other"),
]
KEYS = [k for k, _ in CLASSES]
LABELS = {k: v for k, v in CLASSES}
_INDEX = {k: i for i, k in enumerate(KEYS)}
OTHER = _INDEX["other"]

# node types whose class does not depend on the file they came from
BY_TYPE = {
    "claim": "claims", "memory": "memory", "url": "references",
    "table": "sql", "view": "sql", "procedure": "sql",
    "pipeline": "pipeline", "linkedservice": "pipeline", "trigger": "pipeline",
    "dataflow": "pipeline", "resource": "infra", "folder": "folders",
}

BY_EXT = {
    "python": {".py", ".pyi", ".pyx"},
    "javascript": {".js", ".mjs", ".cjs", ".jsx"},
    "typescript": {".ts", ".tsx", ".mts", ".cts"},
    "jvm": {".java", ".kt", ".kts", ".scala", ".groovy", ".clj"},
    "go": {".go"},
    "rust": {".rs"},
    "cfamily": {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".m", ".mm"},
    "dotnet": {".cs", ".fs", ".vb", ".csproj", ".sln"},
    "scripting": {".rb", ".php", ".pl", ".lua", ".r", ".jl", ".swift", ".dart", ".ex", ".exs"},
    "shell": {".sh", ".bash", ".zsh", ".fish", ".ps1", ".psm1", ".bat", ".cmd"},
    "notebook": {".ipynb"},
    "web": {".html", ".htm", ".css", ".scss", ".sass", ".less", ".vue", ".svelte"},
    "sql": {".sql", ".ddl", ".hql"},
    "config": {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml",
               ".properties", ".env", ".plist"},
    "infra": {".tf", ".tfvars", ".hcl", ".bicep", ".nomad"},
    "tabular": {".csv", ".tsv", ".parquet", ".xlsx", ".xls", ".feather", ".avro", ".orc",
                ".jsonl", ".ndjson", ".db", ".sqlite"},
    "documents": {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".odt", ".rtf", ".key", ".pages"},
    "media": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".tiff",
              ".mp4", ".mov", ".webm", ".mp3", ".wav", ".ttf", ".otf", ".woff", ".woff2"},
    "archive": {".zip", ".7z", ".gz", ".tgz", ".tar", ".bz2", ".xz", ".rar", ".bak", ".bin",
                ".exe", ".dll", ".so", ".dylib", ".whl", ".jar", ".class", ".pyc"},
    "docs": {".md", ".markdown", ".rst", ".txt", ".adoc", ".org", ".tex",
             ".mmd", ".mermaid", ".puml", ".plantuml", ".dot", ".gv"},
}
_EXT = {e: k for k, exts in BY_EXT.items() for e in exts}

BUILD_NAMES = {
    "makefile", "cmakelists.txt", "package.json", "pyproject.toml", "setup.cfg",
    "cargo.toml", "go.mod", "go.sum", "pom.xml", "build.gradle", "build.gradle.kts",
    "settings.gradle", "gemfile", "composer.json", "pipfile", "environment.yml",
    "tsconfig.json", "babel.config.js", "webpack.config.js", "vite.config.ts",
    "vite.config.js", "rollup.config.js", "justfile", "tox.ini", "noxfile.py",
}
CONFIG_NAMES = {".gitignore", ".dockerignore", ".gitattributes", ".editorconfig", ".npmrc",
                ".nvmrc", ".python-version", ".prettierrc", ".eslintrc", ".flake8",
                ".pylintrc", ".pre-commit-config.yaml", "codeowners", ".mailmap"}
INFRA_NAMES = {"dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml",
               "compose.yaml", "jenkinsfile", "procfile", "vagrantfile", ".gitlab-ci.yml",
               "azure-pipelines.yml", "bitbucket-pipelines.yml", "skaffold.yaml"}
INFRA_DIRS = {".github", ".circleci", "k8s", "kubernetes", "helm", "charts", "terraform",
              "infra", "deploy", "deployment", "ansible", ".devcontainer"}
PIPELINE_DIRS = {"dags", "pipelines", "pipeline", "linkedservice", "dataflow", "trigger"}
SPEC_DIRS = {"adr", "adrs", "rfc", "rfcs", "specs", "spec", "design", "designs", "decisions"}
SPEC_WORDS = re.compile(r"(?i)(^|[-_ .])(spec|specs|design|architecture|hld|lld|adr|rfc|"
                        r"contract|schema|proposal)([-_ .]|$)")
TEST_DIRS = {"tests", "test", "__tests__", "testing", "e2e"}
TEST_NAME = re.compile(r"(?i)(^test_|_test\.|\.test\.|\.spec\.|^conftest\.py$|^tests?\.py$)")
CODE = {"python", "javascript", "typescript", "jvm", "go", "rust", "cfamily", "dotnet",
        "scripting", "shell", "notebook"}


def _by_path(path):
    p = (path or "").replace("\\", "/")
    name = os.path.basename(p).lower()
    parts = [x.lower() for x in p.split("/")[:-1]]
    ext = os.path.splitext(name)[1]
    if name.startswith("dockerfile") or name in INFRA_NAMES:
        return "infra"
    if name in BUILD_NAMES or re.match(r"requirements.*\.(txt|in)$", name):
        return "build"
    cls = _EXT.get(ext)
    if name in CONFIG_NAMES or name.startswith(".env"):
        cls = "config"
    if cls in CODE and (TEST_NAME.search(name) or TEST_DIRS & set(parts)):
        return "tests"
    if cls in ("config", "shell") and INFRA_DIRS & set(parts):
        return "infra"
    if cls == "config" and PIPELINE_DIRS & set(parts):
        return "pipeline"
    if cls == "python" and PIPELINE_DIRS & set(parts):
        return "pipeline"
    if cls == "docs" and (SPEC_DIRS & set(parts) or SPEC_WORDS.search(os.path.splitext(name)[0])):
        return "specs"
    if cls:
        return cls
    return "other"


def classify(node_type, path=None):
    """Class key of a node: its type when that decides it, else its file's path."""
    if node_type in BY_TYPE:
        return BY_TYPE[node_type]
    if node_type in ("doc", "concept") and not path:
        return "docs"
    if node_type == "notebook":
        return "notebook"
    if node_type == "module" and not path:
        return "python"          # an import (Python / notebook code is the only source of modules)
    return _by_path(path)


def index(key):
    return _INDEX.get(key, OTHER)


def label(key):
    return LABELS.get(key, "Other")


# ---------------------------------------------------------------------------
# colours: one slot per class, perceptually spaced (OKLCH), both themes
# ---------------------------------------------------------------------------

def _oklch_to_rgb(L, C, h):
    """OKLCH -> sRGB 0..1 (clipped), per the CSS Color 4 reference matrices."""
    a, b = C * math.cos(math.radians(h)), C * math.sin(math.radians(h))
    l_ = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    lin = (4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
           -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
           -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_)

    def gamma(x):
        x = min(1.0, max(0.0, x))
        return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055
    return tuple(gamma(x) for x in lin)


def _hex(rgb):
    return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)


def _rgba(rgb, a):
    return "rgba(" + ",".join(str(round(c * 255)) for c in rgb) + f",{a})"


def _oklab(L, C, h):
    return (L, C * math.cos(math.radians(h)), C * math.sin(math.radians(h)))


def palette(n=None):
    """[(dark rgb, light rgb)] per slot, as far apart as the gamut allows.

    Greedy farthest-point selection in OKLab over a fixed grid of hues, chromas
    and lightnesses (dark-theme inks; the light theme uses the same hue and chroma,
    darker): every slot is the candidate farthest from all slots chosen before it,
    so no two classes share a look, whatever their index. Deterministic: the same
    slot always gets the same colour. The last slot (Other) is a neutral slate."""
    n = n or len(CLASSES)
    cands = [(L, C, h) for h in range(0, 360, 6) for C in (0.11, 0.16) for L in (0.66, 0.76, 0.86)
             if max(_oklch_to_rgb(L, C, h)) < 0.999 and min(_oklch_to_rgb(L, C, h)) > 0.001]
    pts = [_oklab(*c) for c in cands]
    first = min(range(len(cands)), key=lambda i: (abs(cands[i][2] - 250), -cands[i][1], abs(cands[i][0] - 0.76)))
    chosen, best = [first], [math.dist(p, pts[first]) for p in pts]
    while len(chosen) < n - 1:
        i = max(range(len(cands)), key=lambda j: (best[j], -j))
        chosen.append(i)
        best = [min(b, math.dist(p, pts[i])) for b, p in zip(best, pts)]
    out = []
    for i in chosen:
        L, C, h = cands[i]
        out.append((_oklch_to_rgb(L, C, h), _oklch_to_rgb(L - 0.22, C, h)))
    out.append((_oklch_to_rgb(0.70, 0.02, 250), _oklch_to_rgb(0.55, 0.02, 250)))
    return out


def _shift(rgb, deg):
    h, l, s = colorsys.rgb_to_hls(*rgb)
    return colorsys.hls_to_rgb((h + deg / 360) % 1, l, s)


def palette_css():
    """CSS that defines every colour slot: --g<n> (body ink), --glow-g<n>, --gas-g<n>,
    --gas-g<n>-b (universe gas), --g-count, plus swatch rules. Appended after
    app.css, so it replaces the four built-in slots and adds the rest."""
    pal = palette()
    n = len(pal)
    light, dark, forced, rules = [f"--g-count:{n};"], [], [], []
    for i, (d, l_) in enumerate(pal):
        for out, c, ga in ((light, l_, 0.45), (dark, d, 0.45)):
            out.append(f"--g{i}:{_hex(c)};--glow-g{i}:{_rgba(c, ga)};"
                       f"--gas-g{i}:{_rgba(c, 0.5)};--gas-g{i}-b:{_rgba(_shift(c, 28), 0.45)};")
        ink = "GrayText" if i == n - 1 else "CanvasText"
        forced.append(f"--g{i}:{ink};--glow-g{i}:Canvas;--gas-g{i}:Canvas;--gas-g{i}-b:Canvas;")
        rules.append(f'.swatch--dot[data-group="{i}"]{{background:var(--g{i})}}'
                     f".chart .sw.g{i}{{fill:var(--g{i})}}")
    return ("\n/* taxonomy.py: one colour slot per file class */\n"
            ':root,:root[data-theme="light"]{' + "".join(light) + "}\n"
            ':root[data-theme="dark"]{' + "".join(dark) + "}\n"
            "@media (forced-colors: active){:root,:root[data-theme]{" + "".join(forced) + "}}\n"
            + "\n".join(rules) + "\n")

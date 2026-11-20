"""Canonical technology dictionary with names, categories, and aliases.

The dictionary is the first line of normalization — every extracted technology
string is looked up against this catalog before hitting the database. Only
technologies in the catalog (or matched via alias) are stored with a known
category. Unknown strings are stored with category='other' and an auto-name.

Aliases are lowercase. The canonical name is the display name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar


@dataclass(frozen=True)
class TechEntry:
    name: str                      # canonical display name
    category: str                  # one of TECH_CATEGORY_CHOICES keys
    aliases: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Full dictionary — ordered for readability, not lookup performance.
# Lookup is done via the ALIAS_INDEX built at module load.
# ---------------------------------------------------------------------------

TECH_CATALOG: list[TechEntry] = [
    # --- Programming Languages ---
    TechEntry("Python", "language", ("py", "python3", "python2")),
    TechEntry("JavaScript", "language", ("js", "ecmascript", "es6", "es2015")),
    TechEntry("TypeScript", "language", ("ts", "typescript")),
    TechEntry("Java", "language", ("java")),
    TechEntry("Go", "language", ("golang",)),
    TechEntry("Rust", "language", ("rust-lang",)),
    TechEntry("C++", "language", ("cpp", "c plus plus", "cplusplus")),
    TechEntry("C#", "language", ("csharp", "c sharp", "dotnet-csharp")),
    TechEntry("C", "language", ()),
    TechEntry("Ruby", "language", ("ruby-lang",)),
    TechEntry("PHP", "language", ("php8", "php7")),
    TechEntry("Swift", "language", ("swift-lang",)),
    TechEntry("Kotlin", "language", ("kotlin-lang",)),
    TechEntry("Scala", "language", ("scala-lang",)),
    TechEntry("R", "language", ("r-lang", "rlang")),
    TechEntry("Dart", "language", ("dart-lang",)),
    TechEntry("Elixir", "language", ()),
    TechEntry("Erlang", "language", ()),
    TechEntry("Haskell", "language", ()),
    TechEntry("Clojure", "language", ()),
    TechEntry("F#", "language", ("fsharp",)),
    TechEntry("Perl", "language", ()),
    TechEntry("Shell", "language", ("bash", "sh", "zsh", "shell script", "shellscript")),
    TechEntry("Groovy", "language", ()),
    TechEntry("Lua", "language", ()),

    # --- Frontend ---
    TechEntry("React", "frontend", ("reactjs", "react.js")),
    TechEntry("Angular", "frontend", ("angularjs", "angular.js", "angular 2+")),
    TechEntry("Vue.js", "frontend", ("vue", "vuejs")),
    TechEntry("Svelte", "frontend", ("sveltejs",)),
    TechEntry("Next.js", "frontend", ("nextjs", "next js")),
    TechEntry("Nuxt.js", "frontend", ("nuxtjs",)),
    TechEntry("Gatsby", "frontend", ("gatsbyjs",)),
    TechEntry("Remix", "frontend", ("remix.run",)),
    TechEntry("HTML", "frontend", ("html5",)),
    TechEntry("CSS", "frontend", ("css3",)),
    TechEntry("Tailwind CSS", "frontend", ("tailwind", "tailwindcss")),
    TechEntry("Bootstrap", "frontend", ("bootstrap5", "bootstrap4")),
    TechEntry("Webpack", "frontend", ()),
    TechEntry("Vite", "frontend", ()),
    TechEntry("Babel", "frontend", ()),
    TechEntry("SASS", "frontend", ("scss", "sass")),
    TechEntry("Redux", "frontend", ()),
    TechEntry("MobX", "frontend", ()),

    # --- Backend / Frameworks ---
    TechEntry("Django", "backend", ("django-rest-framework", "drf")),
    TechEntry("Flask", "backend", ("flask-python",)),
    TechEntry("FastAPI", "backend", ()),
    TechEntry("Node.js", "backend", ("nodejs", "node js")),
    TechEntry("Express.js", "backend", ("express", "expressjs")),
    TechEntry("NestJS", "backend", ("nest.js",)),
    TechEntry("Spring Boot", "backend", ("spring", "spring framework", "spring-boot")),
    TechEntry("Ruby on Rails", "backend", ("rails", "ror", "ruby on rails")),
    TechEntry("Laravel", "backend", ()),
    TechEntry("Symfony", "backend", ()),
    TechEntry("ASP.NET", "backend", ("asp.net core", "dotnet", ".net core", ".net")),
    TechEntry("Gin", "backend", ("gin-gonic",)),
    TechEntry("Echo", "backend", ()),
    TechEntry("Fiber", "backend", ("gofiber",)),
    TechEntry("GraphQL", "architecture", ("graphql-api",)),
    TechEntry("gRPC", "architecture", ()),
    TechEntry("REST API", "architecture", ("rest", "restful", "restful api")),
    TechEntry("Microservices", "architecture", ("microservice",)),
    TechEntry("Celery", "backend", ()),
    TechEntry("Sidekiq", "backend", ()),
    TechEntry("FastAPI", "backend", ()),

    # --- Databases / Storage ---
    TechEntry("PostgreSQL", "database", ("postgres", "psql", "postgresql")),
    TechEntry("MySQL", "database", ("mariadb",)),
    TechEntry("SQLite", "database", ()),
    TechEntry("MongoDB", "database", ("mongo",)),
    TechEntry("Redis", "database", ()),
    TechEntry("Elasticsearch", "database", ("elastic", "opensearch")),
    TechEntry("Cassandra", "database", ("apache cassandra",)),
    TechEntry("DynamoDB", "database", ("aws dynamodb",)),
    TechEntry("Firestore", "database", ("cloud firestore",)),
    TechEntry("BigQuery", "database", ("google bigquery",)),
    TechEntry("Snowflake", "database", ()),
    TechEntry("ClickHouse", "database", ()),
    TechEntry("Memcached", "database", ()),
    TechEntry("RabbitMQ", "database", ()),
    TechEntry("S3", "database", ("amazon s3", "aws s3")),
    TechEntry("MinIO", "database", ()),
    TechEntry("Neo4j", "database", ()),

    # --- Cloud ---
    TechEntry("AWS", "cloud", ("amazon web services", "amazon aws")),
    TechEntry("Google Cloud", "cloud", ("gcp", "google cloud platform")),
    TechEntry("Microsoft Azure", "cloud", ("azure",)),
    TechEntry("DigitalOcean", "cloud", ("digitalocean")),
    TechEntry("Heroku", "cloud", ()),
    TechEntry("Cloudflare", "cloud", ()),
    TechEntry("Vercel", "cloud", ()),
    TechEntry("Netlify", "cloud", ()),
    TechEntry("Render", "cloud", ()),
    TechEntry("Fly.io", "cloud", ("fly io",)),

    # --- DevOps / Infrastructure ---
    TechEntry("Docker", "devops", ("docker-compose",)),
    TechEntry("Kubernetes", "devops", ("k8s",)),
    TechEntry("Terraform", "devops", ()),
    TechEntry("Ansible", "devops", ()),
    TechEntry("Jenkins", "devops", ()),
    TechEntry("GitHub Actions", "devops", ("github-actions",)),
    TechEntry("GitLab CI", "devops", ("gitlab-ci", "gitlab ci/cd")),
    TechEntry("CircleCI", "devops", ()),
    TechEntry("ArgoCD", "devops", ("argo cd",)),
    TechEntry("Helm", "devops", ()),
    TechEntry("Nginx", "devops", ()),
    TechEntry("Linux", "devops", ("ubuntu", "centos", "debian", "linux os")),
    TechEntry("Prometheus", "devops", ()),
    TechEntry("Grafana", "devops", ()),
    TechEntry("Datadog", "devops", ()),
    TechEntry("Pulumi", "devops", ()),
    TechEntry("Vault", "devops", ("hashicorp vault",)),
    TechEntry("Istio", "devops", ()),
    TechEntry("Linkerd", "devops", ()),

    # --- AI / ML ---
    TechEntry("TensorFlow", "ai_ml", ("tensorflow2",)),
    TechEntry("PyTorch", "ai_ml", ("torch",)),
    TechEntry("Scikit-learn", "ai_ml", ("sklearn", "scikit learn")),
    TechEntry("Keras", "ai_ml", ()),
    TechEntry("Hugging Face", "ai_ml", ("huggingface", "transformers")),
    TechEntry("LangChain", "ai_ml", ()),
    TechEntry("OpenAI", "ai_ml", ("openai api", "chatgpt api")),
    TechEntry("JAX", "ai_ml", ()),
    TechEntry("XGBoost", "ai_ml", ()),
    TechEntry("LightGBM", "ai_ml", ()),
    TechEntry("MLflow", "ai_ml", ()),
    TechEntry("Kubeflow", "ai_ml", ()),
    TechEntry("Ray", "ai_ml", ()),

    # --- Data Engineering ---
    TechEntry("Apache Spark", "data", ("spark", "pyspark")),
    TechEntry("Apache Kafka", "data", ("kafka",)),
    TechEntry("Apache Airflow", "data", ("airflow",)),
    TechEntry("Apache Flink", "data", ("flink",)),
    TechEntry("dbt", "data", ("dbt core", "dbt cloud")),
    TechEntry("Databricks", "data", ()),
    TechEntry("Pandas", "data", ()),
    TechEntry("NumPy", "data", ()),
    TechEntry("Apache Beam", "data", ("beam",)),
    TechEntry("Dask", "data", ()),

    # --- Mobile ---
    TechEntry("React Native", "mobile", ("react-native",)),
    TechEntry("Flutter", "mobile", ()),
    TechEntry("Android", "mobile", ("android sdk",)),
    TechEntry("iOS", "mobile", ("uikit", "swiftui")),

    # --- Development Tools ---
    TechEntry("Git", "tool", ("github", "gitlab", "bitbucket")),
    TechEntry("Jira", "tool", ()),
    TechEntry("Confluence", "tool", ()),
    TechEntry("Slack", "tool", ()),
    TechEntry("VS Code", "tool", ("vscode",)),
    TechEntry("IntelliJ IDEA", "tool", ("intellij",)),
]

# ---------------------------------------------------------------------------
# Index: alias (lowercase, stripped) → TechEntry
# Also indexes the canonical name itself (lowercased).
# ---------------------------------------------------------------------------

ALIAS_INDEX: dict[str, TechEntry] = {}

for _entry in TECH_CATALOG:
    _key = _entry.name.lower().strip()
    if _key not in ALIAS_INDEX:
        ALIAS_INDEX[_key] = _entry
    for _alias in _entry.aliases:
        _alias_key = _alias.lower().strip()
        if _alias_key not in ALIAS_INDEX:
            ALIAS_INDEX[_alias_key] = _entry


def lookup_technology(raw_name: str) -> TechEntry | None:
    """Return the canonical TechEntry for a raw extracted technology string.

    Returns None when the string does not match any entry in the dictionary.
    Callers should still store unknown technologies with category='other'.
    """
    return ALIAS_INDEX.get(raw_name.lower().strip())


def all_tech_names() -> list[str]:
    """Return all canonical names for seeding the Technology table."""
    return [entry.name for entry in TECH_CATALOG]

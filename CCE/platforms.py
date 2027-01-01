"""Inventory choices. Only collector formats can match an XML report."""

from .upload_processors import FORMATS

XML_NAMES = {
    "linux": "Linux (Ubuntu, RHEL 등)",
    "windows": "Windows",
    "nginx": "NGINX",
    "apache": "Apache HTTP Server",
    "db": "MariaDB",
    "docker": "Docker",
    "k8s": "Kubernetes",
}
PLATFORM_GROUPS = {
    "XML 점검 지원": {code: XML_NAMES.get(code, code) for code in FORMATS},
    "운영체제": {
        "macos": "macOS",
        "freebsd": "FreeBSD",
        "aix": "AIX",
        "solaris": "Solaris",
        "hp-ux": "HP-UX",
        "android": "Android",
        "ios": "iOS",
    },
    "데이터베이스 · 캐시": {
        "mysql": "MySQL",
        "postgresql": "PostgreSQL",
        "oracle": "Oracle Database",
        "mssql": "Microsoft SQL Server",
        "mongodb": "MongoDB",
        "redis": "Redis",
        "valkey": "Valkey",
        "elasticsearch": "Elasticsearch",
        "opensearch": "OpenSearch",
    },
    "웹 · 미들웨어": {
        "was": "WAS (기타)",
        "tomcat": "Apache Tomcat",
        "iis": "Microsoft IIS",
        "wildfly": "WildFly",
        "weblogic": "WebLogic",
        "jeus": "JEUS",
        "webtob": "WebtoB",
        "kafka": "Kafka",
        "rabbitmq": "RabbitMQ",
    },
    "가상화 · 컨테이너": {
        "container": "컨테이너 (기타)",
        "podman": "Podman",
        "esxi": "VMware ESXi",
        "hyper-v": "Hyper-V",
        "proxmox": "Proxmox VE",
        "openshift": "OpenShift",
    },
    "네트워크 · 보안": {
        "router": "라우터",
        "switch": "스위치",
        "firewall": "방화벽",
        "waf": "WAF",
        "vpn": "VPN",
        "load-balancer": "로드 밸런서",
        "nas": "NAS",
    },
}
ASSET_PLATFORMS = {
    code: label for group in PLATFORM_GROUPS.values() for code, label in group.items()
}

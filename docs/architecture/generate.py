"""Generate missing Draw.io sources. Existing diagrams may contain manual edits.

누락된 Draw.io 원본만 생성해 기존 도해의 수동 편집을 보존한다."""

from pathlib import Path
from xml.etree import ElementTree as ET

NAVY = "#102F40"
TEAL = "#067467"
BLUE = "#2759A3"
AMBER = "#994D08"
INK = "#1D3749"
MUTED = "#476072"
WHITE = "#FFFFFF"


class Diagram:
    def __init__(self, number, title, subtitle, evidence):
        self.file = ET.Element("mxfile", host="app.diagrams.net")
        page = ET.SubElement(self.file, "diagram", name=title, id=f"cce-{number}")
        model = ET.SubElement(
            page,
            "mxGraphModel",
            grid="0",
            pageWidth="1320",
            pageHeight="800",
            page="1",
            background=WHITE,
        )
        self.root = ET.SubElement(model, "root")
        ET.SubElement(self.root, "mxCell", id="0")
        ET.SubElement(self.root, "mxCell", id="1", parent="0")
        self.box(0, 0, 1320, 800, "#F4F7FA")
        self.box(0, 0, 1320, 112, NAVY)
        self.text(32, 12, 1070, 50, title, 30, WHITE, True)
        self.text(32, 62, 1110, 32, subtitle, 17, "#D3E8ED")
        self.text(1120, 24, 175, 55, f"CCE    /    {number}", 23, "#78E3CB", True)
        self.text(
            32,
            751,
            1270,
            34,
            f"2026-12-26    ·    코드 기준 구성도    ·    {evidence}",
            14,
            MUTED,
        )

    def cell(self, x, y, w, h, style, label=""):
        ident = str(len(self.root))
        cell = ET.SubElement(
            self.root,
            "mxCell",
            id=ident,
            parent="1",
            vertex="1",
            value=label,
            style=style + ";rounded=0;html=1;fontFamily=Apple SD Gothic Neo;",
        )
        ET.SubElement(
            cell,
            "mxGeometry",
            x=str(x),
            y=str(y),
            width=str(w),
            height=str(h),
            **{"as": "geometry"},
        )
        return ident

    def box(self, x, y, w, h, fill, stroke="none"):
        return self.cell(x, y, w, h, f"fillColor={fill};strokeColor={stroke}")

    def text(self, x, y, w, h, value, size=17, color=INK, bold=False):
        self.cell(
            x,
            y,
            w,
            h,
            f"text;strokeColor=none;fillColor=none;align=left;verticalAlign=middle;fontSize={size};fontColor={color};fontStyle={int(bold)}",
            value,
        )

    def icon(self, x, y, name):
        if name.startswith("gcp2."):
            style = f"shape=mxgraph.{name};fillColor=#4285F4;strokeColor=none"
        else:
            color = {
                "elastic_load_balancing": "#8C4FFF",
                "rds": "#C925D1",
                "elastic_file_system": "#6A9206",
                "s3": "#6A9206",
                "cost_explorer": "#498707",
                "cloudwatch": "#E7157B",
                "compute_optimizer": "#E7157B",
                "security_hub": "#DD344C",
            }.get(name, "#ED7100")
            style = f"shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.{name};fillColor={color};strokeColor=#FFFFFF;gradientColor=none"
        self.cell(x, y, 40, 40, style)

    def card(self, x, y, w, h, title, desc, icons=(), accent=TEAL):
        self.box(x, y, w, h, WHITE, "#D3DFE7")
        self.box(x, y, 5, h, accent)
        offset = x + 19
        for icon in icons:
            self.icon(offset, y + 16, icon)
            offset += 47
        self.text(offset, y + 12, w - (offset - x) - 10, 45, title, 19, accent, True)
        self.text(x + 19, y + 60, w - 32, h - 71, desc, 16)

    def arrow(self, x1, y1, x2, y2):
        edge = ET.SubElement(
            self.root,
            "mxCell",
            id=str(len(self.root)),
            parent="1",
            edge="1",
            style="endArrow=block;strokeWidth=2;strokeColor=#47697C;rounded=0;",
        )
        geometry = ET.SubElement(edge, "mxGeometry", relative="1", **{"as": "geometry"})
        for x, y, end in [(x1, y1, "sourcePoint"), (x2, y2, "targetPoint")]:
            ET.SubElement(geometry, "mxPoint", x=str(x), y=str(y), **{"as": end})

    def save(self, name):
        path = Path(__file__).with_name(name + ".drawio")
        if path.exists() or path.with_suffix(".png").exists():
            raise FileExistsError(f"Preserving existing diagram: {name}")
        ET.indent(self.file)
        with path.open("xb") as dest:
            ET.ElementTree(self.file).write(
                dest, encoding="UTF-8", xml_declaration=True
            )


def platform():
    d = Diagram(
        "01",
        "CCE Platform   /   보안 운영 아키텍처",
        "AWS 사설망 배포 구성   ·   웹 서비스는 ECS Fargate 또는 EKS 중 하나를 선택합니다.",
        "infra/aws/{ecs,eks,storage}.tf   ·   infra/chart/templates   ·   wsgi.py   ·   CCE/insights.py   ·   rust/main.rs",
    )
    for x, title in [
        (32, "01    접근 제어"),
        (432, "02    애플리케이션"),
        (904, "03    영구 저장소"),
    ]:
        d.text(x, 128, 340, 34, title, 17, MUTED, True)
    d.card(
        32,
        180,
        330,
        124,
        "운영자 · 검토자",
        "승인된 네트워크 대역<br>브라우저 · MFA · 역할별 권한",
    )
    d.arrow(197, 304, 197, 357)
    d.text(211, 314, 132, 32, "HTTPS 443", 15, MUTED)
    d.card(
        32,
        358,
        330,
        124,
        "내부 ALB",
        "인증서 기반 TLS 종료<br>상태 확인   GET /healthz",
        ["elastic_load_balancing"],
    )
    d.arrow(362, 421, 432, 421)
    d.text(364, 383, 66, 31, "8443", 14, MUTED, True)
    d.card(
        432,
        180,
        402,
        124,
        "ECS Fargate   /   EKS",
        "Fargate 태스크 또는 Kubernetes Pod<br>EKS 기본 구성은 관리형 노드 그룹",
        ["ecs", "eks"],
        AMBER,
    )
    d.arrow(633, 304, 633, 357)
    d.text(648, 314, 185, 32, "웹 컨테이너 실행", 15, MUTED)
    d.card(
        432,
        358,
        402,
        124,
        "Flask   /   Gunicorn",
        "XML 검증과 자산 매칭 · 조치 SLA<br>재점검 승인 · 감사 로그 · 보고서 암호화",
        accent=AMBER,
    )
    d.card(
        904,
        180,
        384,
        124,
        "RDS PostgreSQL",
        "Multi-AZ · TCP 5432 · verify-full<br>자산 · 계정 · 조치 및 감사 이력",
        ["rds"],
        BLUE,
    )
    d.card(
        904,
        358,
        384,
        124,
        "Amazon EFS   /   S3",
        "EFS 기본 · TLS 2049 · 액세스 포인트<br>S3 선택 · HTTPS 443 · 암호화 객체",
        ["elastic_file_system", "s3"],
        BLUE,
    )
    d.arrow(834, 378, 904, 270)
    d.arrow(834, 442, 904, 442)
    d.arrow(633, 482, 633, 544)
    d.text(648, 495, 173, 32, "운영 지표 내보내기", 15, MUTED)
    d.card(
        32,
        545,
        330,
        151,
        "Prometheus   /   Grafana",
        "HTTPS /metrics · Bearer 인증<br>운영 지표 15개 시각화<br>선택 설정 · 별도 운영",
        accent=BLUE,
    )
    d.arrow(432, 620, 362, 620)
    d.card(
        432,
        545,
        402,
        151,
        "CCE 운영 지표",
        "대시보드 · HTTPS /metrics · 서버 CLI<br>Rust Collector에서 Security Hub 조회<br>확장 형식은 탐지 지표 4개 추가",
        ["security_hub"],
    )
    d.arrow(834, 620, 904, 620)
    d.card(
        904,
        545,
        384,
        151,
        "CCE Ops   /   Rust",
        "HTTPS 직접 조회 또는 .prom 파일 분석<br>시점 비교 · SLA 위반 및 알림 실패 판정<br>FinOps 직접 조회 또는 JSON 분석",
    )
    d.text(
        32,
        706,
        1250,
        32,
        "운영 경계    웹 승인과 데이터 변경은 CCE에서 수행합니다. Rust 앱은 데이터베이스에 접근하지 않습니다.",
        16,
        TEAL,
        True,
    )
    d.save("platform")


def finops():
    d = Diagram(
        "02",
        "CCE Ops   /   멀티클라우드 FinOps",
        "서비스 한 개 또는 네임스페이스 한 개를 분석합니다. 비용과 사용률의 대상 범위는 별도로 표시합니다.",
        "rust/collect/ecs.rs   ·   rust/collect/cost.rs   ·   rust/collect/gcp.rs   ·   rust/finops.rs",
    )
    for x, title in [
        (32, "01    클라우드 데이터"),
        (524, "02    승인된 실행 환경"),
        (962, "03    로컬 분석"),
    ]:
        d.text(x, 128, 350, 34, title, 17, MUTED, True)
    d.card(
        32,
        178,
        426,
        150,
        "Amazon ECS",
        "서비스 상태와 Spot 전략 · CloudWatch<br>Cost Explorer 비용 · Compute Optimizer<br>Savings Plans 이용률 · 충당률 · 권고",
        ["ecs", "cloudwatch", "cost_explorer", "compute_optimizer"],
        AMBER,
    )
    d.arrow(458, 253, 524, 253)
    d.card(
        524,
        178,
        367,
        150,
        "ECS Collector   /   Rust",
        "STS로 호출 계정 검증<br>태그 또는 계정·리전의 ECS 상각 비용<br>사용률은 서비스, 약정은 계정 기준",
        accent=AMBER,
    )
    d.card(
        32,
        368,
        426,
        150,
        "Cloud Run   /   GKE",
        "Cloud Monitoring 시계열<br>Cloud Billing 상세 내보내기 · BigQuery<br>비용 조회 시 쿼리당 1 GiB 한도",
        [
            "gcp2.cloud_run",
            "gcp2.container_engine",
            "gcp2.cloud_monitoring",
            "gcp2.bigquery",
        ],
        BLUE,
    )
    d.arrow(458, 443, 524, 443)
    d.card(
        524,
        368,
        367,
        150,
        "GCP Collector   /   Rust",
        "ADC로 인증 · 프로젝트와 위치 필터<br>Cloud Run 서비스 또는 GKE 네임스페이스<br>크레딧을 반영하고 청구 통화 유지",
        accent=BLUE,
    )
    d.arrow(891, 253, 962, 253)
    d.arrow(891, 443, 962, 443)
    d.card(
        962,
        178,
        326,
        340,
        "CCE Ops   /   Rust",
        "cce-finops/1 JSON<br>직접 조회 · 파일 · 표준 입력<br><br>최근 7일과 직전 7일 비교<br>CPU · 메모리 P95와 관측 범위<br>비용 누락 시 증감 계산 보류<br><br>터미널 · HTML · JSON<br>파일 분석은 인증 불필요",
    )
    d.box(32, 561, 1256, 165, "#E2F2EF")
    for x, heading, body in [
        (
            55,
            "비용 귀속",
            "공유 호스트 비용과 서비스 비용을<br>구분합니다. 서로 다른 통화와 범위를<br>합산하지 않습니다.",
        ),
        (
            473,
            "데이터 경계",
            "Collector는 집계만 전달합니다.<br>계정 ID, 프로젝트명, 리소스 이름과<br>인증 정보는 입력에서 제외합니다.",
        ),
        (
            890,
            "변경 관리",
            "권고는 용량 검토의 근거입니다.<br>변경 전후 지연 시간, 오류율과<br>비용 추세를 비교합니다.",
        ),
    ]:
        d.text(x, 578, 360, 34, heading, 18, TEAL, True)
        d.text(x, 612, 366, 97, body, 17)
    d.save("finops")


if __name__ == "__main__":
    platform()
    finops()

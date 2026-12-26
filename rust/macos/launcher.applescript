-- Only the bundled Rust executable handles reports and cloud API requests.
-- 보고서와 클라우드 API 요청은 번들에 포함된 Rust 실행 파일만 처리한다.
on selectOne(messageLabel, modeList)
    set selected to choose from list modeList with title "CCE Ops" with prompt messageLabel default items {item 1 of modeList}
    if selected is false then error number -128
    return item 1 of selected
end selectOne

on ecsOptions()
    set scope to my selectOne("ECS 비용 범위를 선택하세요. 태그 조회에는 CCE_ECS_TAG_KEY와 CCE_ECS_TAG_VALUE가 필요합니다.", {"서비스 사용률만", "계정·리전 전체 ECS 비용 (유료)", "태그별 ECS 비용 (유료)"})
    set args to " collect ecs"
    if scope begins with "계정" then set args to args & " --cost-scope regional"
    if scope begins with "태그" then set args to args & " --cost-scope tag"
    set extras to my selectOne("추가 분석을 선택하세요. Compute Optimizer는 Fargate 전용이고 Savings Plans는 연결 계정 전체를 조회합니다.", {"추가 조회 없음", "Compute Optimizer", "Savings Plans (유료)", "Compute Optimizer + Savings Plans (유료)"})
    if extras contains "Compute Optimizer" then set args to args & " --optimizer"
    if extras contains "Savings Plans" then
        set args to args & " --savings-plans"
        set coverageText to text returned of (display dialog "목표 충당률(%)을 1~100 사이의 정수로 입력하세요. 비워 두면 목표 비교를 생략합니다." default answer "" with title "CCE Ops")
        if coverageText is not "" then
            if length of coverageText > 3 then error "목표 충당률은 1~100 사이의 정수입니다."
            repeat with digit in characters of coverageText
                if "0123456789" does not contain (contents of digit) then error "목표 충당률은 1~100 사이의 정수입니다."
            end repeat
            if (coverageText as integer) < 1 or (coverageText as integer) > 100 then error "목표 충당률은 1~100 사이의 정수입니다."
            set args to args & " --target-coverage " & quoted form of coverageText
        end if
    end if
    return args
end ecsOptions

on collectorOptions(modeChoice)
    if modeChoice is "ECS 직접 분석" then return my ecsOptions()
    if modeChoice is "운영 서버 직접 분석" then
        set scope to my selectOne("운영 지표의 조회 범위를 선택하세요.", {"CCE 서버만", "CCE 서버와 AWS Security Hub 통계"})
        if scope is "CCE 서버만" then return " collect ops"
        return " collect ops --security-hub"
    end if
    if modeChoice is "Cloud Run 직접 분석" then
        set args to " collect cloud-run"
    else
        set args to " collect gke"
    end if
    set scope to my selectOne("비용을 포함하면 BigQuery 쿼리를 실행합니다. 쿼리당 처리 한도는 1 GiB입니다.", {"사용률만", "비용 포함 (유료)"})
    if scope is "비용 포함 (유료)" then set args to args & " --billing"
    return args
end collectorOptions

on collectorCommand(executablePath)
    -- Finder does not inherit terminal exports. Keep secret values out of dialog fields.
    -- Finder는 터미널의 환경 변수를 상속하지 않는다. 대화상자에는 비밀 값을 입력하지 않는다.
    set sourceChoice to my selectOne("승인된 환경에서 앱을 실행했거나 1Password 참조가 있는 환경 파일을 준비해야 합니다.", {"현재 실행 환경", "1Password CLI 환경 파일"})
    if sourceChoice is "현재 실행 환경" then return quoted form of executablePath
    set envPath to POSIX path of (choose file with prompt "직접 검토한 Collector 전용 환경 파일을 선택하세요. 비밀 값은 op:// 참조로만 지정합니다.")
    set opPath to do shell script "if test -x /opt/homebrew/bin/op; then echo /opt/homebrew/bin/op; elif test -x /usr/local/bin/op; then echo /usr/local/bin/op; fi"
    if opPath is "" then error "1Password CLI 설치 경로와 데스크톱 앱 연동을 확인하세요."
    return quoted form of opPath & " run --env-file " & quoted form of envPath & " -- " & quoted form of executablePath
end collectorCommand

on run
    try
        set executablePath to POSIX path of (path to resource "cce-ops")
        set modes to {"운영 지표 분석", "두 시점 비교", "FinOps 분석", "운영 지표 예시", "FinOps 예시", "ECS 직접 분석", "Cloud Run 직접 분석", "GKE 직접 분석", "운영 서버 직접 분석"}
        set modeChoice to my selectOne("직접 분석은 외부 API에 연결합니다. 파일과 예시는 로컬에서 분석합니다.", modes)
        set outputName to "cce.ops.html"
        if modeChoice ends with "직접 분석" then
            if modeChoice is not "운영 서버 직접 분석" then set outputName to "finops.ops.html"
            set commandLine to my collectorCommand(executablePath)
            set commandLine to commandLine & my collectorOptions(modeChoice)
        else
            set commandLine to quoted form of executablePath
            set filePrompt to "CCE 운영 지표 파일(.prom)을 선택하세요."
            if modeChoice begins with "FinOps" then
                set commandLine to commandLine & " --finops"
                set filePrompt to "ECS 또는 GCP FinOps Collector의 집계 파일(.finops.json)을 선택하세요."
                set outputName to "finops.ops.html"
            end if
            if modeChoice ends with "예시" then
                set commandLine to commandLine & " --demo"
            else
                set currentFile to choose file with prompt filePrompt
                set commandLine to commandLine & " " & quoted form of (POSIX path of currentFile)
                if modeChoice is "두 시점 비교" then
                    set earlierFile to choose file with prompt "같은 환경에서 생성한 이전 시점의 운영 지표를 선택하세요."
                    set commandLine to commandLine & " --baseline " & quoted form of (POSIX path of earlierFile)
                end if
            end if
        end if
        set reportPath to POSIX path of (choose file name with prompt "새 HTML 보고서의 경로를 지정하세요." default name outputName)
        if reportPath does not end with ".html" then set reportPath to reportPath & ".html"
        set commandLine to commandLine & " --format html --output " & quoted form of reportPath
        if modeChoice ends with "직접 분석" then
            try
                do shell script commandLine & " 2>/dev/null"
            on error
                error "조회에 실패했습니다. Collector 환경 설정과 인증, API 권한, 새 출력 파일 경로를 확인하세요."
            end try
        else
            do shell script commandLine
        end if
        do shell script "/usr/bin/open " & quoted form of reportPath
    on error errorText number errorNumber
        if errorNumber is not -128 then display alert "CCE Ops" message errorText as warning
    end try
end run

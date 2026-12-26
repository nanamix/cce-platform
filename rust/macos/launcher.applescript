-- Only the bundled Rust executable receives the input file. / 입력 파일은 번들에 포함된 Rust 실행 파일에만 전달한다.
on run
    try
        set executablePath to POSIX path of (path to resource "cce-ops")
        set modes to {"운영 지표 분석", "두 시점 비교", "FinOps 분석", "운영 지표 예시", "FinOps 예시"}
        set selected to choose from list modes with title "CCE Ops" with prompt "분석 유형을 선택하세요. 모든 보고서는 로컬에서 생성됩니다." default items {"운영 지표 분석"}
        if selected is false then return
        set modeChoice to item 1 of selected
        set commandLine to quoted form of executablePath & " --format html"
        set filePrompt to "CCE 운영 지표 파일(.prom)을 선택하세요."
        set outputName to "cce.ops.html"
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
        set reportPath to POSIX path of (choose file name with prompt "새 HTML 보고서의 경로를 지정하세요." default name outputName)
        if reportPath does not end with ".html" then set reportPath to reportPath & ".html"
        do shell script commandLine & " --output " & quoted form of reportPath
        do shell script "/usr/bin/open " & quoted form of reportPath
    on error errorText number errorNumber
        if errorNumber is not -128 then display alert "CCE Ops" message errorText as warning
    end try
end run

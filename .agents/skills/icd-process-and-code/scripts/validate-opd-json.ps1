<#
.SYNOPSIS
    Validates Outpatient Summary Sheet JSON records for required fields (HN and Principal Diagnosis)
    and outputs a standardized handoff JSON payload for the next ICD Coding Automate skill.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$InputPath,

    [Parameter(Mandatory = $false)]
    [string]$OutputPath,

    [Parameter(Mandatory = $false)]
    [switch]$FailOnRejected
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Test-IsMissingValue {
    param([object]$Value)
    if ($null -eq $Value) { return $true }
    $str = ([string]$Value).Trim()
    if ([string]::IsNullOrWhiteSpace($str)) { return $true }
    if ($str -in @('-', '--', 'N/A', 'n/a', 'NA', 'None', 'none', 'null')) { return $true }
    return $false
}

function ConvertTo-StringArray {
    param([object]$Value)
    if ($null -eq $Value) { return @() }
    if ($Value -is [System.Collections.IEnumerable] -and -not ($Value -is [string])) {
        $items = @()
        foreach ($item in $Value) {
            if (-not (Test-IsMissingValue $item)) {
                $items += ([string]$item).Trim()
            }
        }
        return ,$items
    }
    if (Test-IsMissingValue $Value) { return @() }
    return ,@(([string]$Value).Trim())
}

function Get-OptionalProp {
    param(
        [object]$Obj,
        [string]$Name,
        [object]$Default = $null
    )
    if ($null -eq $Obj) { return $Default }
    if ($Obj.PSObject.Properties.Name -contains $Name) {
        return $Obj.$Name
    }
    return $Default
}

if (-not (Test-Path -LiteralPath $InputPath)) {
    Write-Error "Input file not found: $InputPath"
    exit 2
}

$rawJson = Get-Content -LiteralPath $InputPath -Raw -Encoding UTF8
$parsed = $rawJson | ConvertFrom-Json

# Support either a raw array of cases, an object with "cases", or an existing handoff object ("validated_cases" + "rejected_cases")
$rawCases = @()
if ($parsed -is [System.Collections.IEnumerable] -and -not ($parsed -is [pscustomobject])) {
    $rawCases = @($parsed)
} elseif ($parsed.PSObject.Properties.Name -contains 'cases') {
    $rawCases = @($parsed.cases)
} elseif (($parsed.PSObject.Properties.Name -contains 'validated_cases') -or ($parsed.PSObject.Properties.Name -contains 'rejected_cases')) {
    $v = Get-OptionalProp $parsed 'validated_cases' @()
    $r = Get-OptionalProp $parsed 'rejected_cases' @()
    $rawCases = @($v) + @($r)
} else {
    $rawCases = @($parsed)
}

# Pre-count HNs for batch duplicate detection
$hnCounts = @{}
foreach ($c in $rawCases) {
    $hnVal = Get-OptionalProp $c 'hn' (Get-OptionalProp $c 'HN' $null)
    if (-not (Test-IsMissingValue $hnVal)) {
        $normHn = ([string]$hnVal).Trim()
        if ($hnCounts.ContainsKey($normHn)) {
            $hnCounts[$normHn]++
        } else {
            $hnCounts[$normHn] = 1
        }
    }
}

$validatedCases = New-Object System.Collections.Generic.List[object]
$rejectedCases = New-Object System.Collections.Generic.List[object]
$passedClean = 0
$passedWithWarnings = 0
$failedCount = 0

$index = 0
foreach ($case in $rawCases) {
    $index++
    $errors = New-Object System.Collections.Generic.List[string]
    $warnings = New-Object System.Collections.Generic.List[string]

    $caseId = Get-OptionalProp $case 'case_id' "Case $index"
    $sourcePage = Get-OptionalProp $case 'source_page' $null

    $hnRaw = Get-OptionalProp $case 'hn' (Get-OptionalProp $case 'HN' $null)
    $hn = if (Test-IsMissingValue $hnRaw) { '' } else { ([string]$hnRaw).Trim() }

    $patientObj = Get-OptionalProp $case 'patient' $null
    $fullName = Get-OptionalProp $patientObj 'full_name' (Get-OptionalProp $case 'full_name' $null)
    $gender = Get-OptionalProp $patientObj 'gender' (Get-OptionalProp $case 'gender' $null)
    $ageYears = Get-OptionalProp $patientObj 'age_years' (Get-OptionalProp $case 'age_years' $null)

    $clinicalObj = Get-OptionalProp $case 'clinical_data' $case
    $principalDxRaw = Get-OptionalProp $clinicalObj 'principal_diagnosis' (Get-OptionalProp $case 'Principal Diagnosis' $null)
    $principalDx = if (Test-IsMissingValue $principalDxRaw) { $null } else { ([string]$principalDxRaw).Trim() }

    $comorbidity = ConvertTo-StringArray (Get-OptionalProp $clinicalObj 'comorbidity' (Get-OptionalProp $case 'Comorbidity' $null))
    $complications = ConvertTo-StringArray (Get-OptionalProp $clinicalObj 'complications' (Get-OptionalProp $case 'Complications' $null))
    $otherDx = ConvertTo-StringArray (Get-OptionalProp $clinicalObj 'other_diagnosis' (Get-OptionalProp $case 'Other Diagnosis' $null))
    $procedure = ConvertTo-StringArray (Get-OptionalProp $clinicalObj 'procedure' (Get-OptionalProp $case 'Procedure' $null))

    $wfObj = Get-OptionalProp $case 'workflow_context' $null
    $sourceType = Get-OptionalProp $wfObj 'source_type' 'emr_summary'
    $iteration = Get-OptionalProp $wfObj 'iteration' 1
    $coderNotes = Get-OptionalProp $wfObj 'coder_additional_conditions' $null

    # Required Field Checks (Blocking)
    if (Test-IsMissingValue $hn) {
        $errors.Add('MISSING_REQUIRED_FIELD: HN')
    } else {
        if ($hn -notmatch '^\d{2}-\d{6}$') {
            $warnings.Add("INVALID_HN_FORMAT: '$hn' does not match XX-XXXXXX")
        }
        if ($hnCounts[$hn] -gt 1) {
            $warnings.Add("DUPLICATE_HN_IN_BATCH: '$hn' appears $($hnCounts[$hn]) times")
        }
    }

    if (Test-IsMissingValue $principalDx) {
        $errors.Add('MISSING_REQUIRED_FIELD: Principal Diagnosis')
    }

    if ((Test-IsMissingValue $gender) -or ($null -eq $ageYears)) {
        $warnings.Add('MISSING_DEMOGRAPHICS: gender or age_years is missing')
    }

    $handoffReady = ($errors.Count -eq 0)
    $status = if (-not $handoffReady) {
        'FAIL'
    } elseif ($warnings.Count -gt 0) {
        'PASS_WITH_WARNINGS'
    } else {
        'PASS'
    }

    $normalizedCase = [pscustomobject]@{
        case_id     = $caseId
        source_page = $sourcePage
        hn          = $hn
        patient     = [pscustomobject]@{
            full_name = if (Test-IsMissingValue $fullName) { $null } else { ([string]$fullName).Trim() }
            gender    = if (Test-IsMissingValue $gender) { $null } else { ([string]$gender).Trim() }
            age_years = $ageYears
        }
        clinical_data = [pscustomobject]@{
            principal_diagnosis = $principalDx
            comorbidity         = @($comorbidity)
            complications       = @($complications)
            other_diagnosis     = @($otherDx)
            procedure           = @($procedure)
        }
        workflow_context = [pscustomobject]@{
            source_type                 = $sourceType
            iteration                   = $iteration
            coder_additional_conditions = $coderNotes
        }
        validation = [pscustomobject]@{
            status        = $status
            handoff_ready = $handoffReady
            errors        = @($errors.ToArray())
            warnings      = @($warnings.ToArray())
        }
    }

    if ($handoffReady) {
        $validatedCases.Add($normalizedCase)
        if ($status -eq 'PASS_WITH_WARNINGS') { $passedWithWarnings++ } else { $passedClean++ }
    } else {
        $rejectedCases.Add($normalizedCase)
        $failedCount++
    }
}

$result = [pscustomobject]@{
    workflow_step   = 'receive_and_validate_data'
    next_step       = 'analyze_diagnosis_and_identify_principal_diagnosis'
    processed_at    = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ssK')
    summary         = [pscustomobject]@{
        total_cases          = $rawCases.Count
        passed               = $passedClean
        passed_with_warnings = $passedWithWarnings
        failed               = $failedCount
    }
    validated_cases = @($validatedCases.ToArray())
    rejected_cases  = @($rejectedCases.ToArray())
}

$jsonOut = $result | ConvertTo-Json -Depth 10

if (-not [string]::IsNullOrWhiteSpace($OutputPath)) {
    $outDir = Split-Path -Parent $OutputPath
    if (-not [string]::IsNullOrWhiteSpace($outDir) -and -not (Test-Path -LiteralPath $outDir)) {
        New-Item -ItemType Directory -Path $outDir -Force | Out-Null
    }
    Set-Content -LiteralPath $OutputPath -Value $jsonOut -Encoding UTF8
}

Write-Output "Validation complete: total=$($rawCases.Count), passed=$passedClean, warnings=$passedWithWarnings, failed=$failedCount"

if ($failedCount -gt 0) {
    foreach ($rej in $rejectedCases) {
        Write-Output "  [FAIL] $($rej.case_id) (HN='$($rej.hn)'): $($rej.validation.errors -join '; ')"
    }
    if ($FailOnRejected) {
        exit 1
    }
}

exit 0

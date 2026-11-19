param (
    [string]$server = "http://localhost:5000/api/invoice/print/",
    [Parameter(Mandatory=$true)][string]$invoiceID
)

$job = Start-Job -ScriptBlock {
    param($s, $id)
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest -Uri "$s$id" -UseBasicParsing -TimeoutSec 30 -ErrorAction Stop
} -ArgumentList $server, $invoiceID

try {
    $job | Wait-Job -Timeout 30 | Out-Null
    Receive-Job $job -ErrorAction SilentlyContinue -ErrorVariable jobError | Out-Null

    if ($jobError)                  { throw "Job failed: $jobError" }
    if ($job.State -ne 'Completed') { throw "Job did not complete (state: $($job.State))" }
}
finally {
    $job | Stop-Job   -ErrorAction SilentlyContinue
    $job | Remove-Job -Force -ErrorAction SilentlyContinue
}
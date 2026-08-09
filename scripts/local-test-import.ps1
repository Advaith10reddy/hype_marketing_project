param(
    [Parameter(Mandatory = $true)]
    [string]$InventoryCsv,

    [Parameter(Mandatory = $true)]
    [string]$ImagesDir,

    [string]$ApiBaseUrl = "http://localhost:8080",

    [string]$AuthToken = "dev:demo-admin",

    [string]$ProductsCsvOut = ".\tmp-products-for-import.csv",

    [ValidateSet("client_shot", "official_brand", "scraped", "ai_generated", "templated")]
    [string]$ImageSource = "client_shot",

    [ValidateSet("cleared", "unverified", "internal_only")]
    [string]$RightsStatus = "cleared",

    [int]$MaxImages = 0,

    [switch]$SkipProducts,

    [switch]$SkipInventory
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Net.Http

function Get-FieldValue {
    param(
        [pscustomobject]$Row,
        [string[]]$Names
    )

    foreach ($name in $Names) {
        $property = $Row.PSObject.Properties[$name]
        if ($null -ne $property -and -not [string]::IsNullOrWhiteSpace([string]$property.Value)) {
            return [string]$property.Value
        }
    }
    return ""
}

function Parse-SizeMl {
    param([string]$Value)

    if ([string]::IsNullOrWhiteSpace($Value)) {
        return $null
    }

    $match = [regex]::Match($Value, "\d+")
    if ($match.Success) {
        return [int]$match.Value
    }
    return $null
}

function Resolve-Category {
    param(
        [string]$Name,
        [string]$CategoryName,
        [string]$CategoryGroupName
    )

    $text = (($Name + " " + $CategoryName + " " + $CategoryGroupName).ToLowerInvariant())

    if ($text -match "\bwine\b|champagne|prosecco|pinot|cabernet|merlot|sauvignon|rose\b|riesling") {
        return "wine"
    }
    if ($text -match "\bbeer\b|ipa|lager|stout|ale|pilsner|porter|seltzer") {
        return "beer"
    }
    if ($text -match "tequila|mezcal") {
        return "tequila"
    }
    if ($text -match "\bvodka\b") {
        return "vodka"
    }
    if ($text -match "\brum\b") {
        return "rum"
    }
    if ($text -match "\bgin\b") {
        return "gin"
    }
    if ($text -match "whisk|whiskey|bourbon|scotch|rye|single malt") {
        return "whiskey"
    }
    return "other"
}

function Invoke-MultipartUpload {
    param(
        [string]$Url,
        [string]$BearerToken,
        [string]$FilePath,
        [hashtable]$Fields
    )

    $handler = New-Object System.Net.Http.HttpClientHandler
    $client = New-Object System.Net.Http.HttpClient($handler)
    $client.Timeout = [TimeSpan]::FromMinutes(10)
    $client.DefaultRequestHeaders.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", $BearerToken)
    $client.DefaultRequestHeaders.Accept.Add(
        [System.Net.Http.Headers.MediaTypeWithQualityHeaderValue]::new("application/json")
    )

    try {
        $form = New-Object System.Net.Http.MultipartFormDataContent

        foreach ($key in $Fields.Keys) {
            $form.Add(
                [System.Net.Http.StringContent]::new([string]$Fields[$key]),
                $key
            )
        }

        $stream = [System.IO.File]::OpenRead($FilePath)
        try {
            $fileContent = New-Object System.Net.Http.StreamContent($stream)
            $extension = [System.IO.Path]::GetExtension($FilePath).ToLowerInvariant()
            $contentType = switch ($extension) {
                ".png" { "image/png" }
                ".jpg" { "image/jpeg" }
                ".jpeg" { "image/jpeg" }
                ".webp" { "image/webp" }
                ".mp4" { "video/mp4" }
                ".mov" { "video/quicktime" }
                default { "application/octet-stream" }
            }
            $fileContent.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse($contentType)
            $form.Add($fileContent, "file", [System.IO.Path]::GetFileName($FilePath))

            $response = $client.PostAsync($Url, $form).GetAwaiter().GetResult()
            $body = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
            if (-not $response.IsSuccessStatusCode) {
                throw "Upload failed: $($response.StatusCode) $body"
            }

            if ([string]::IsNullOrWhiteSpace($body)) {
                return $null
            }
            return $body | ConvertFrom-Json
        }
        finally {
            $stream.Dispose()
        }
    }
    finally {
        $client.Dispose()
    }
}

function Get-AllPages {
    param(
        [string]$BaseUrl,
        [string]$Path,
        [hashtable]$Headers
    )

    $items = @()
    $offset = 0
    $limit = 200

    do {
        $separator = "?"
        if ($Path.Contains("?")) {
            $separator = "&"
        }

        $uri = "$BaseUrl$Path$separator" + "limit=$limit&offset=$offset"
        $page = Invoke-RestMethod -Headers $Headers -Uri $uri
        if ($null -ne $page.items) {
            $items += $page.items
        }
        $offset += [int]$page.limit
    } while ($offset -lt [int]$page.total)

    return $items
}

$inventoryPath = (Resolve-Path $InventoryCsv).Path
$imagesPath = (Resolve-Path $ImagesDir).Path
$productsOutPath = [System.IO.Path]::GetFullPath((Join-Path (Get-Location) $ProductsCsvOut))

Write-Host ""
Write-Host "Checking API..." -ForegroundColor Cyan
try {
    $null = Invoke-RestMethod -Uri "$ApiBaseUrl/healthz"
}
catch {
    throw "API is not reachable at $ApiBaseUrl. Start the backend first."
}

$headers = @{ Authorization = "Bearer $AuthToken" }

Write-Host "Reading inventory CSV: $inventoryPath" -ForegroundColor Cyan
$rows = Import-Csv $inventoryPath
if ($rows.Count -eq 0) {
    throw "Inventory CSV has no data rows."
}

Write-Host "Building product import CSV..." -ForegroundColor Cyan
$productRows = foreach ($row in $rows) {
    $sku = Get-FieldValue $row @("SKU", "sku", "Sku")
    $name = Get-FieldValue $row @("Name", "name")
    $size = Get-FieldValue $row @("Size", "size")
    $cost = Get-FieldValue $row @("Unit Cost", "unit_cost", "Cost", "cost")
    $price = Get-FieldValue $row @("Retail Price", "retail_price", "Price", "price")
    $categoryName = Get-FieldValue $row @("Category Name", "category_name")
    $categoryGroupName = Get-FieldValue $row @("Category Group Name", "category_group_name")

    if ([string]::IsNullOrWhiteSpace($sku) -or [string]::IsNullOrWhiteSpace($name)) {
        continue
    }

    [pscustomobject]@{
        sku = $sku
        name = $name
        category = Resolve-Category -Name $name -CategoryName $categoryName -CategoryGroupName $categoryGroupName
        subcategory = if ($categoryName) { $categoryName } else { $categoryGroupName }
        size_ml = Parse-SizeMl $size
        cost = $cost
        price = $price
        stock_code = Get-FieldValue $row @("Stock Code", "stock_code")
        category_group_name = $categoryGroupName
        qty_on_hand = Get-FieldValue $row @("Qty On Hand", "qty_on_hand")
        total_qty_on_hand = Get-FieldValue $row @("Total Qty On Hand", "total_qty_on_hand")
        margin = Get-FieldValue $row @("Margin", "margin")
        source_id = Get-FieldValue $row @("ID", "id")
    }
}

if (-not (Test-Path (Split-Path $productsOutPath -Parent))) {
    New-Item -ItemType Directory -Path (Split-Path $productsOutPath -Parent) | Out-Null
}

$productRows | Export-Csv -NoTypeInformation -Encoding UTF8 $productsOutPath
Write-Host "Saved product CSV to $productsOutPath" -ForegroundColor Green

if (-not $SkipProducts) {
    Write-Host "Importing products..." -ForegroundColor Cyan
    $productImport = Invoke-MultipartUpload `
        -Url "$ApiBaseUrl/products/import-csv" `
        -BearerToken $AuthToken `
        -FilePath $productsOutPath `
        -Fields @{}
    Write-Host ("Products imported: created={0}, updated={1}, failed={2}" -f $productImport.created, $productImport.updated, $productImport.failed) -ForegroundColor Green
}
else {
    Write-Host "Skipping product import." -ForegroundColor Yellow
}

if (-not $SkipInventory) {
    Write-Host "Importing inventory..." -ForegroundColor Cyan
    $inventoryImport = Invoke-MultipartUpload `
        -Url "$ApiBaseUrl/ingestion/inventory" `
        -BearerToken $AuthToken `
        -FilePath $inventoryPath `
        -Fields @{}
    Write-Host ("Inventory imported: processed={0}, failed={1}, duplicate={2}" -f $inventoryImport.rows_processed, $inventoryImport.rows_failed, $inventoryImport.duplicate) -ForegroundColor Green
}
else {
    Write-Host "Skipping inventory import." -ForegroundColor Yellow
}

Write-Host "Loading products..." -ForegroundColor Cyan
$products = Get-AllPages -BaseUrl $ApiBaseUrl -Path "/products" -Headers $headers
$productsBySku = @{}
foreach ($product in $products) {
    $productsBySku["$($product.sku)"] = "$($product.id)"
}

Write-Host "Loading existing assets..." -ForegroundColor Cyan
$assets = Get-AllPages -BaseUrl $ApiBaseUrl -Path "/assets" -Headers $headers
$existingAssetKeys = @{}
foreach ($asset in $assets) {
    if ($null -ne $asset.product_id -and $null -ne $asset.filename) {
        $existingAssetKeys["$($asset.product_id)|$($asset.filename)"] = $true
    }
}

$imageFiles = Get-ChildItem $imagesPath -File | Sort-Object Name
if ($MaxImages -gt 0) {
    $imageFiles = $imageFiles | Select-Object -First $MaxImages
}

$uploaded = 0
$skippedNoProduct = 0
$skippedExisting = 0

Write-Host "Uploading images..." -ForegroundColor Cyan
foreach ($image in $imageFiles) {
    $sku = $image.BaseName
    $productId = $productsBySku[$sku]

    if ([string]::IsNullOrWhiteSpace($productId)) {
        $skippedNoProduct++
        continue
    }

    $existingKey = "$productId|$($image.Name)"
    if ($existingAssetKeys.ContainsKey($existingKey)) {
        $skippedExisting++
        continue
    }

    Invoke-MultipartUpload `
        -Url "$ApiBaseUrl/assets/upload" `
        -BearerToken $AuthToken `
        -FilePath $image.FullName `
        -Fields @{
            source = $ImageSource
            rights_status = $RightsStatus
            product_id = $productId
        } | Out-Null

    $existingAssetKeys[$existingKey] = $true
    $uploaded++

    if (($uploaded % 25) -eq 0) {
        Write-Host "Uploaded $uploaded images..." -ForegroundColor DarkGray
    }
}

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host ("Products CSV: {0}" -f $productsOutPath)
Write-Host ("Images uploaded: {0}" -f $uploaded)
Write-Host ("Images skipped (no matching product): {0}" -f $skippedNoProduct)
Write-Host ("Images skipped (already uploaded): {0}" -f $skippedExisting)
Write-Host ""
Write-Host "Next: open http://localhost:3000/queue and generate a draft." -ForegroundColor Cyan

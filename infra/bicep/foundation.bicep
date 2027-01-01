// Nigeria Weather Intelligence (NWI) - Azure integration/foundation resources.
//
// Deploys the shared platform services at resource-group scope:
//   * Log Analytics workspace (Container Apps logs)
//   * Storage account + private Blob container (NWI object storage)
//   * Azure Container Registry (Basic, admin user disabled)
//   * PostgreSQL Flexible Server + database `nwi` (integration/test sizing by default)
//   * Container Apps environment
//   * User-assigned managed identities and least-privilege role assignments
//   * Action group + monthly budget alerts
//
// Application containers and jobs are deployed separately by apps.bicep so
// images can be built with the API internal URL before revisions are created.
//
// No secrets belong in parameter files. Pass postgresAdminPassword as a
// secure deployment parameter (or from a secret store/CI secret).

targetScope = 'resourceGroup'

@description('Short lowercase project prefix used in resource names.')
@minLength(2)
@maxLength(8)
param baseName string = 'nwi'

@description('Deployment stage suffix. Integration is the first cloud stage.')
@allowed(['integration', 'staging', 'production'])
param environmentName string = 'integration'

@description('Azure region for all resources. Confirm service/free-tier availability before deploying.')
param location string = resourceGroup().location

@description('Private Blob container name for raw and processed artefacts.')
@minLength(3)
@maxLength(63)
param storageContainerName string = 'nwi-data'

@description('PostgreSQL Flexible Server administrator login.')
@minLength(1)
@maxLength(32)
param postgresAdminLogin string = 'nwiadmin'

@description('PostgreSQL Flexible Server administrator password.')
@secure()
@minLength(12)
param postgresAdminPassword string

@description('PostgreSQL Flexible Server compute SKU. B1MS is the documented student/demo baseline.')
param postgresSkuName string = 'Standard_B1ms'

@description('PostgreSQL Flexible Server compute tier matching postgresSkuName.')
param postgresTier string = 'Burstable'

@description('PostgreSQL storage in GB. 32 GB matches the documented student/free-tier baseline.')
@minValue(32)
@maxValue(16384)
param postgresStorageSizeGB int = 32

@description('Log Analytics workspace retention in days.')
@minValue(7)
@maxValue(730)
param logRetentionDays int = 30

@description('Monthly Azure budget amount in billing currency. Alerts fire at 80% actual and 100% forecasted.')
@minValue(1)
param budgetAmount int = 25

@description('First day of the monthly budget period (UTC, ISO 8601).')
param budgetStartDate string = '${utcNow('yyyy-MM')}-01T00:00:00Z'

@description('Email address that receives budget and operational alert notifications.')
@minLength(3)
param alertEmail string

@description('Additional resource tags.')
param tags object = {}

var uniqueSuffix = uniqueString(resourceGroup().id)
var environmentShort = take(environmentName, 3)
var allTags = union(tags, {
  project: 'nwi'
  stage: environmentName
  managedBy: 'bicep'
})

// Names are deterministic within the resource group. Globally unique names
// (storage, registry, PostgreSQL) include a hash suffix.
var logAnalyticsName = 'log-${baseName}-${environmentName}'
var storageAccountName = toLower(take('st${baseName}${environmentShort}${uniqueSuffix}', 24))
var acrName = toLower(take('cr${baseName}${environmentShort}${uniqueSuffix}', 50))
var postgresServerName = 'pg-${baseName}-${environmentName}-${take(uniqueSuffix, 8)}'
var containerEnvName = 'cae-${baseName}-${environmentName}'
var apiIdentityName = 'id-${baseName}-api-${environmentName}'
var webIdentityName = 'id-${baseName}-web-${environmentName}'
var actionGroupName = 'ag-${baseName}-${environmentName}'
var budgetName = 'budget-${baseName}-${environmentName}'

// Application names are shared with apps.bicep and the deployment smoke tests.
var apiAppName = 'ca-${baseName}-api-${environmentName}'
var webAppName = 'ca-${baseName}-web-${environmentName}'
var migrateJobName = 'job-${baseName}-migrate-${environmentName}'
var pipelineJobName = 'job-${baseName}-pipeline-${environmentName}'

var storageBlobDataContributorRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
)
var acrPullRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '7f951dda-4f17-4892-bb37-07307a718526'
)

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2022-10-01' = {
  name: logAnalyticsName
  location: location
  tags: allTags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: logRetentionDays
    features: {
      enableLogAccessUsingOnlyResourcePermissions: true
    }
  }
}

resource storageAccount 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: storageAccountName
  location: location
  tags: allTags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: 'Enabled'
    supportsHttpsTrafficOnly: true
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: 'Allow'
    }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-01-01' = {
  parent: storageAccount
  name: 'default'
}

resource blobContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: storageContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  tags: allTags
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
    publicNetworkAccess: 'Enabled'
    networkRuleBypassOptions: 'AzureServices'
  }
}

resource postgresServer 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: postgresServerName
  location: location
  tags: allTags
  sku: {
    name: postgresSkuName
    tier: postgresTier
  }
  properties: {
    version: '16'
    administratorLogin: postgresAdminLogin
    administratorLoginPassword: postgresAdminPassword
    storage: {
      storageSizeGB: postgresStorageSizeGB
    }
    backup: {
      backupRetentionDays: 7
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
    network: {
      publicNetworkAccess: 'Enabled'
    }
    authConfig: {
      activeDirectoryAuth: 'Disabled'
      passwordAuth: 'Enabled'
    }
  }
}

resource nwiDatabase 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: postgresServer
  name: 'nwi'
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

// Integration-stage access for Azure-hosted Container Apps/Jobs only.
// Replace with VNet integration + private endpoints for production.
resource allowAzureServices 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2024-08-01' = {
  parent: postgresServer
  name: 'AllowAzureServices'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
}

resource containerEnvironment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: containerEnvName
  location: location
  tags: allTags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
  }
}

resource apiIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: apiIdentityName
  location: location
  tags: allTags
}

resource webIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: webIdentityName
  location: location
  tags: allTags
}

// The API, migration and pipeline workloads share apiIdentity. It can read/write
// Blob data and pull images; webIdentity can only pull images.
resource apiStorageRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storageAccount.id, apiIdentity.id, storageBlobDataContributorRoleId)
  scope: storageAccount
  properties: {
    roleDefinitionId: storageBlobDataContributorRoleId
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    description: 'NWI API and pipeline jobs read/write Blob artefacts.'
  }
}

resource apiAcrPullRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, apiIdentity.id, acrPullRoleId)
  scope: registry
  properties: {
    roleDefinitionId: acrPullRoleId
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    description: 'NWI API and jobs pull images from ACR.'
  }
}

resource webAcrPullRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, webIdentity.id, acrPullRoleId)
  scope: registry
  properties: {
    roleDefinitionId: acrPullRoleId
    principalId: webIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    description: 'NWI web pulls its image from ACR.'
  }
}

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: actionGroupName
  location: 'global'
  tags: allTags
  properties: {
    groupShortName: take(toLower('${baseName}${environmentShort}'), 12)
    enabled: true
    emailReceivers: [
      {
        name: 'nwi-ops-email'
        emailAddress: alertEmail
        useCommonAlertSchema: true
      }
    ]
  }
}

resource budget 'Microsoft.Consumption/budgets@2023-05-01' = {
  name: budgetName
  properties: {
    category: 'Cost'
    amount: budgetAmount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: budgetStartDate
    }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: [alertEmail]
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: [alertEmail]
      }
    }
  }
}

output resourceGroupName string = resourceGroup().name
output location string = location
output logAnalyticsWorkspaceId string = logAnalytics.id
output storageAccountName string = storageAccount.name
output storageAccountUrl string = 'https://${storageAccount.name}.blob.${environment().suffixes.storage}'
output storageContainerName string = blobContainer.name
output acrName string = registry.name
output acrLoginServer string = registry.properties.loginServer
output postgresServerName string = postgresServer.name
output postgresFqdn string = postgresServer.properties.fullyQualifiedDomainName
output containerEnvironmentName string = containerEnvironment.name
output containerEnvironmentId string = containerEnvironment.id
output environmentDefaultDomain string = containerEnvironment.properties.defaultDomain
output apiIdentityId string = apiIdentity.id
output apiIdentityClientId string = apiIdentity.properties.clientId
output webIdentityId string = webIdentity.id
output webIdentityClientId string = webIdentity.properties.clientId
output apiAppName string = apiAppName
output webAppName string = webAppName
output migrateJobName string = migrateJobName
output pipelineJobName string = pipelineJobName
output actionGroupId string = actionGroup.id
output apiInternalUrl string = 'https://${apiAppName}.internal.${containerEnvironment.properties.defaultDomain}'
output webUrl string = 'https://${webAppName}.${containerEnvironment.properties.defaultDomain}'

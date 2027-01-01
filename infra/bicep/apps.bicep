// Nigeria Weather Intelligence (NWI) - Azure Container Apps and Jobs.
//
// Deploys the application layer against resources created by foundation.bicep:
//   * ca-<base>-api-<stage>        internal-ingress API Container App
//   * ca-<base>-web-<stage>        external-ingress Next.js Container App
//   * job-<base>-migrate-<stage>   manual Alembic migration job
//   * job-<base>-pipeline-<stage>  scheduled `nwi-pipeline tick` job
//   * Azure Monitor scheduled query alert on API 5xx response logs
//
// Images must already be pushed to the ACR referenced by acrLoginServer. The
// web image must have been built with NWI_API_INTERNAL_URL=apiInternalUrl
// (https://<api-app>.internal.<environment-default-domain>) because Next.js
// bakes rewrites at build time.

targetScope = 'resourceGroup'

@description('Short lowercase project prefix matching foundation.bicep.')
@minLength(2)
@maxLength(8)
param baseName string = 'nwi'

@description('Deployment stage suffix matching foundation.bicep.')
@allowed(['integration', 'staging', 'production'])
param environmentName string = 'integration'

@description('Azure region matching the foundation resources.')
param location string = resourceGroup().location

@description('Full API/worker image reference, e.g. <acr>.azurecr.io/nwi-api:<tag>.')
param apiImage string

@description('Full web image reference, e.g. <acr>.azurecr.io/nwi-web:<tag>.')
param webImage string

@description('ACR login server used to pull images.')
param acrLoginServer string

@description('Container Apps environment resource ID from foundation outputs.')
param containerEnvironmentId string

@description('Container Apps environment default domain from foundation outputs.')
param environmentDefaultDomain string

@description('Log Analytics workspace resource ID for the API 5xx alert.')
param logAnalyticsWorkspaceId string

@description('Action group resource ID for alert notifications.')
param actionGroupId string

@description('PostgreSQL Flexible Server administrator login.')
@minLength(1)
@maxLength(32)
param postgresAdminLogin string = 'nwiadmin'

@description('PostgreSQL Flexible Server administrator password; used only by migration and role-provisioning jobs.')
@secure()
@minLength(12)
param postgresAdminPassword string

@description('Least-privilege PostgreSQL role used by the API and pipeline jobs.')
@minLength(1)
@maxLength(63)
param appDatabaseRole string = 'nwi_app'

@description('Password for the least-privilege application database role.')
@secure()
@minLength(12)
param appDatabasePassword string

@description('PostgreSQL Flexible Server FQDN from foundation outputs.')
param postgresFqdn string

@description('Blob Storage account HTTPS URL from foundation outputs.')
param storageAccountUrl string

@description('Blob container name (private).')
@minLength(3)
@maxLength(63)
param storageContainerName string = 'nwi-data'

@description('Blob key prefix isolating this stage inside the container.')
param storagePrefix string = environmentName

@description('API/jobs user-assigned managed identity resource ID.')
param apiIdentityId string

@description('API/jobs user-assigned managed identity client ID (AZURE_CLIENT_ID).')
param apiIdentityClientId string

@description('Web user-assigned managed identity resource ID.')
param webIdentityId string

@description('Ingestion horizon in hours for the pipeline job (default 168 h = 7 days).')
@minValue(6)
@maxValue(240)
param ingestLeadHours int = 168

@description('Container Apps Job cron expression (UTC, standard 5 fields) for pipeline ticks.')
param pipelineScheduleCron string = '30 */6 * * *'

@description('Retention age threshold in hours for superseded/failed runs.')
param retentionOlderThanHours int = 120

@description('Number of superseded runs per model to keep beyond the current published run.')
param retentionKeepSupersededPerModel int = 2

@description('Maximum pipeline attempts per stage before dead-lettering.')
@minValue(1)
@maxValue(10)
param pipelineMaxAttempts int = 3

@description('API replica minimum (0 enables scale-to-zero for the integration stage).')
@minValue(0)
@maxValue(10)
param apiMinReplicas int = 0

@description('API replica maximum.')
@minValue(1)
@maxValue(20)
param apiMaxReplicas int = 2

@description('Web replica minimum (0 enables scale-to-zero).')
@minValue(0)
@maxValue(10)
param webMinReplicas int = 0

@description('Web replica maximum.')
@minValue(1)
@maxValue(20)
param webMaxReplicas int = 2

@description('API/worker log level.')
@allowed(['DEBUG', 'INFO', 'WARNING', 'ERROR'])
param logLevel string = 'INFO'

@description('API rate limit requests per client per window.')
@minValue(1)
@maxValue(100000)
param rateLimitRequests int = 300

@description('API rate limit window in seconds.')
@minValue(1)
@maxValue(3600)
param rateLimitWindowSeconds int = 60

@description('Additional resource tags.')
param tags object = {}

var allTags = union(tags, {
  project: 'nwi'
  stage: environmentName
  managedBy: 'bicep'
})

var apiAppName = 'ca-${baseName}-api-${environmentName}'
var webAppName = 'ca-${baseName}-web-${environmentName}'
var migrateJobName = 'job-${baseName}-migrate-${environmentName}'
var dbRoleJobName = 'job-${baseName}-db-role-${environmentName}'
var pipelineJobName = 'job-${baseName}-pipeline-${environmentName}'
var alertName = 'alert-${baseName}-api-5xx-${environmentName}'

var webUrl = 'https://${webAppName}.${environmentDefaultDomain}'
var apiInternalUrl = 'https://${apiAppName}.internal.${environmentDefaultDomain}'

// Percent-encode passwords so reserved URL characters survive psycopg's URL
// parser. PostgreSQL Flexible Server requires TLS. The application role is
// used by the API/pipeline; the admin login is only used by migrations and
// one-time role provisioning.
var adminDatabaseUrl = 'postgresql+psycopg://${postgresAdminLogin}:${uriComponent(postgresAdminPassword)}@${postgresFqdn}:5432/nwi?sslmode=require'
var appDatabaseUrl = 'postgresql+psycopg://${appDatabaseRole}:${uriComponent(appDatabasePassword)}@${postgresFqdn}:5432/nwi?sslmode=require'

var baseBackendEnv = [
  {
    name: 'NWI_ENV'
    value: environmentName
  }
  {
    name: 'NWI_DATABASE_AUTO_CREATE'
    value: 'false'
  }
  {
    name: 'NWI_STORAGE_DRIVER'
    value: 'azure_blob'
  }
  {
    name: 'NWI_AZURE_STORAGE_ACCOUNT_URL'
    value: storageAccountUrl
  }
  {
    name: 'NWI_AZURE_STORAGE_CONTAINER'
    value: storageContainerName
  }
  {
    name: 'NWI_AZURE_STORAGE_PREFIX'
    value: storagePrefix
  }
  {
    name: 'NWI_DATA_DIR'
    value: '/tmp/nwi-data'
  }
  {
    name: 'NWI_GEOGRAPHY_DIR'
    value: '/app/datasets/geography'
  }
  {
    name: 'NWI_PARAMETER_CONFIG'
    value: '/app/datasets/parameter-config/parameters.json'
  }
  {
    name: 'NWI_LOG_JSON'
    value: 'true'
  }
  {
    name: 'NWI_LOG_LEVEL'
    value: logLevel
  }
  {
    name: 'NWI_API_CORS_ORIGINS'
    value: webUrl
  }
  {
    name: 'NWI_INGEST_LEAD_HOURS'
    value: string(ingestLeadHours)
  }
  {
    name: 'NWI_PIPELINE_MAX_ATTEMPTS'
    value: string(pipelineMaxAttempts)
  }
  {
    name: 'NWI_RETENTION_OLDER_THAN_HOURS'
    value: string(retentionOlderThanHours)
  }
  {
    name: 'NWI_RETENTION_KEEP_SUPERSEDED_PER_MODEL'
    value: string(retentionKeepSupersededPerModel)
  }
  {
    name: 'NWI_RATE_LIMIT_ENABLED'
    value: 'true'
  }
  {
    name: 'NWI_RATE_LIMIT_REQUESTS'
    value: string(rateLimitRequests)
  }
  {
    name: 'NWI_RATE_LIMIT_WINDOW_SECONDS'
    value: string(rateLimitWindowSeconds)
  }
  {
    name: 'NWI_RATE_LIMIT_TRUST_FORWARDED_FOR'
    value: 'true'
  }
  {
    name: 'AZURE_CLIENT_ID'
    value: apiIdentityClientId
  }
]

var apiEnv = concat(
  [
    {
      name: 'NWI_DATABASE_URL'
      secretRef: 'app-database-url'
    }
  ],
  baseBackendEnv
)

var migrationEnv = concat(
  [
    {
      name: 'NWI_DATABASE_URL'
      secretRef: 'admin-database-url'
    }
  ],
  baseBackendEnv
)

var dbRoleEnv = [
  {
    name: 'NWI_DATABASE_URL'
    secretRef: 'admin-database-url'
  }
  {
    name: 'NWI_APP_DB_ROLE'
    value: appDatabaseRole
  }
  {
    name: 'NWI_APP_DB_PASSWORD'
    secretRef: 'app-db-password'
  }
  {
    name: 'NWI_LOG_JSON'
    value: 'true'
  }
  {
    name: 'NWI_LOG_LEVEL'
    value: logLevel
  }
]

var apiContainer = {
  name: 'api'
  image: apiImage
  env: apiEnv
  resources: {
    cpu: json('0.5')
    memory: '1Gi'
  }
  probes: [
    {
      type: 'Startup'
      httpGet: {
        path: '/'
        port: 8000
        scheme: 'HTTP'
      }
      initialDelaySeconds: 5
      periodSeconds: 5
      timeoutSeconds: 3
      failureThreshold: 12
      successThreshold: 1
    }
    {
      type: 'Readiness'
      httpGet: {
        path: '/api/v1/health'
        port: 8000
        scheme: 'HTTP'
      }
      initialDelaySeconds: 5
      periodSeconds: 10
      timeoutSeconds: 5
      failureThreshold: 3
      successThreshold: 1
    }
    {
      type: 'Liveness'
      httpGet: {
        path: '/'
        port: 8000
        scheme: 'HTTP'
      }
      initialDelaySeconds: 10
      periodSeconds: 30
      timeoutSeconds: 5
      failureThreshold: 3
      successThreshold: 1
    }
  ]
}

var webContainer = {
  name: 'web'
  image: webImage
  resources: {
    cpu: json('0.25')
    memory: '0.5Gi'
  }
  probes: [
    {
      type: 'Startup'
      httpGet: {
        path: '/'
        port: 3000
        scheme: 'HTTP'
      }
      initialDelaySeconds: 5
      periodSeconds: 5
      timeoutSeconds: 3
      failureThreshold: 12
      successThreshold: 1
    }
    {
      type: 'Readiness'
      httpGet: {
        path: '/'
        port: 3000
        scheme: 'HTTP'
      }
      initialDelaySeconds: 5
      periodSeconds: 10
      timeoutSeconds: 5
      failureThreshold: 3
      successThreshold: 1
    }
    {
      type: 'Liveness'
      httpGet: {
        path: '/'
        port: 3000
        scheme: 'HTTP'
      }
      initialDelaySeconds: 10
      periodSeconds: 30
      timeoutSeconds: 5
      failureThreshold: 3
      successThreshold: 1
    }
  ]
}

var adminDbSecrets = [
  {
    name: 'admin-database-url'
    value: adminDatabaseUrl
  }
]

var appDbSecrets = [
  {
    name: 'app-database-url'
    value: appDatabaseUrl
  }
]

var dbRoleJobSecrets = [
  {
    name: 'admin-database-url'
    value: adminDatabaseUrl
  }
  {
    name: 'app-db-password'
    value: appDatabasePassword
  }
]

var apiSecrets = appDbSecrets

resource apiApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: apiAppName
  location: location
  tags: allTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${apiIdentityId}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerEnvironmentId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
        traffic: [
          {
            latestRevision: true
            weight: 100
          }
        ]
      }
      registries: [
        {
          server: acrLoginServer
          identity: apiIdentityId
        }
      ]
      secrets: apiSecrets
    }
    template: {
      containers: [apiContainer]
      scale: {
        minReplicas: apiMinReplicas
        maxReplicas: apiMaxReplicas
        rules: [
          {
            name: 'http'
            http: {
              metadata: {
                concurrentRequests: '50'
              }
            }
          }
        ]
      }
    }
  }
}

resource webApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: webAppName
  location: location
  tags: allTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${webIdentityId}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerEnvironmentId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 3000
        transport: 'auto'
        allowInsecure: false
        traffic: [
          {
            latestRevision: true
            weight: 100
          }
        ]
      }
      registries: [
        {
          server: acrLoginServer
          identity: webIdentityId
        }
      ]
    }
    template: {
      containers: [webContainer]
      scale: {
        minReplicas: webMinReplicas
        maxReplicas: webMaxReplicas
        rules: [
          {
            name: 'http'
            http: {
              metadata: {
                concurrentRequests: '100'
              }
            }
          }
        ]
      }
    }
  }
}

resource migrateJob 'Microsoft.App/jobs@2024-03-01' = {
  name: migrateJobName
  location: location
  tags: allTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${apiIdentityId}': {}
    }
  }
  properties: {
    environmentId: containerEnvironmentId
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 600
      replicaRetryLimit: 1
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: [
        {
          server: acrLoginServer
          identity: apiIdentityId
        }
      ]
      secrets: adminDbSecrets
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: apiImage
          command: [
            'alembic'
            'upgrade'
            'head'
          ]
          env: migrationEnv
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
        }
      ]
    }
  }
}

resource dbRoleJob 'Microsoft.App/jobs@2024-03-01' = {
  name: dbRoleJobName
  location: location
  tags: allTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${apiIdentityId}': {}
    }
  }
  properties: {
    environmentId: containerEnvironmentId
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 300
      replicaRetryLimit: 1
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: [
        {
          server: acrLoginServer
          identity: apiIdentityId
        }
      ]
      secrets: dbRoleJobSecrets
    }
    template: {
      containers: [
        {
          name: 'db-role'
          image: apiImage
          command: [
            'python'
            'scripts/provision_db_role.py'
          ]
          env: dbRoleEnv
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
        }
      ]
    }
  }
}

resource pipelineJob 'Microsoft.App/jobs@2024-03-01' = {
  name: pipelineJobName
  location: location
  tags: allTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${apiIdentityId}': {}
    }
  }
  properties: {
    environmentId: containerEnvironmentId
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 3600
      replicaRetryLimit: 1
      scheduleTriggerConfig: {
        cronExpression: pipelineScheduleCron
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: [
        {
          server: acrLoginServer
          identity: apiIdentityId
        }
      ]
      secrets: appDbSecrets
    }
    template: {
      containers: [
        {
          name: 'pipeline'
          image: apiImage
          command: [
            'nwi-pipeline'
            'tick'
          ]
          env: apiEnv
          resources: {
            cpu: json('1.0')
            memory: '2Gi'
          }
        }
      ]
    }
  }
}

// Fires when JSON API request logs contain a 5xx status code. The log line is
// emitted by nwi_api's request middleware with NWI_LOG_JSON=true.
resource api5xxAlert 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = {
  name: alertName
  location: location
  tags: allTags
  properties: {
    displayName: 'NWI API 5xx responses (${environmentName})'
    description: 'Fires when one or more API requests return HTTP 5xx in the evaluation window.'
    severity: 2
    enabled: true
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    scopes: [
      logAnalyticsWorkspaceId
    ]
    criteria: {
      allOf: [
        {
          query: 'ContainerAppConsoleLogs_CL | where ContainerAppName_s == "${apiAppName}" | where Log_s has "status_code" | extend status = toint(parse_json(Log_s).status_code) | where status >= 500 | summarize ResponseCount = count()'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [
        actionGroupId
      ]
    }
  }
}

output apiAppName string = apiApp.name
output webAppName string = webApp.name
output apiInternalUrl string = apiInternalUrl
output webUrl string = webUrl
output migrateJobName string = migrateJob.name
output dbRoleJobName string = dbRoleJob.name
output pipelineJobName string = pipelineJob.name
output api5xxAlertName string = api5xxAlert.name

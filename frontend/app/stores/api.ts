import type { ContractList } from '~/utils/contracts'
import type { B24Frame } from '@bitrix24/b24jssdk'
import { withoutTrailingSlash } from 'ufo'
import type { ColdClientsResponse, ColdDecision, ColdDecisionResult, ColdFilters, ColdPreview, ColdTarget, ReminderLogItem, ReminderRunResult, ReminderSettings, ProcessPipeline, ReminderStatus, TodayResponse } from '~/utils/reminders'

export const useApiStore = defineStore(
  'api',
  () => {
    let $b24: null | B24Frame = null
    const config = useRuntimeConfig()
    const apiUrl = withoutTrailingSlash(config.public.apiUrl)

    const tokenJWT = ref('')

    const isInitTokenJWT = computed(() => {
      return tokenJWT.value.length > 2
    })

    const $api = $fetch.create({
      baseURL: apiUrl,
      headers: {
        'Content-Type': 'application/json'
      }
    })

    /**
     * Authorization header with the current JWT for protected backend routes.
     *
     * Note: the public lifecycle endpoints `/api/install` and `/api/getToken`
     * intentionally do NOT send this header — the JWT does not exist yet at
     * that point (it is issued by `/api/getToken`).
     *
     * @returns headers object with the `Authorization: Bearer <jwt>` entry
     */
    const authHeaders = (): HeadersInit => buildAuthHeaders(tokenJWT.value)

    // Health check
    const checkHealth = async (): Promise<{
      status: string
      backend: string
      timestamp: number
    }> => {
      try {
        return await $api('/api/health', {
          headers: authHeaders()
        })
      } catch {
        throw new Error('Backend health check failed')
      }
    }

    // API
    const getEnum = async (): Promise<string[]> => {
      return await $api('/api/enum', {
        headers: authHeaders()
      })
    }

    const getList = async (): Promise<string[]> => {
      return await $api('/api/list', {
        headers: authHeaders()
      })
    }

    const postInstall = async (data: Record<string, unknown>): Promise<Record<string, unknown>> => {
      return await $api('/api/install', {
        method: 'POST',
        body: JSON.stringify(data),
      })
    }

    const telemetryTest = async (): Promise<{
      status: string
      fired_events: string[]
      fired_count: number
      session_id: string
      portal_domain: string
    }> => {
      return await $api('/api/telemetry/test', {
        headers: authHeaders()
      })
    }

    // Reminders of cold clients
    const getReminderSettings = async (): Promise<ReminderSettings> => {
      return await $api('/api/reminders/settings', {
        headers: authHeaders()
      })
    }

    const saveReminderSettings = async (data: Partial<ReminderSettings>): Promise<ReminderSettings> => {
      return await $api('/api/reminders/settings', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify(data)
      })
    }

    const getReminderLogs = async (status?: ReminderStatus): Promise<{ items: ReminderLogItem[] }> => {
      return await $api('/api/reminders/logs', {
        headers: authHeaders(),
        query: status ? { status } : {}
      })
    }

    const getProcessStages = async (): Promise<{ processes: ProcessPipeline[] }> => {
      return await $api('/api/reminders/process-stages', { headers: authHeaders() })
    }

    const getToday = async (): Promise<TodayResponse> => {
      return await $api('/api/reminders/today', { headers: authHeaders() })
    }

    const runReminders = async (): Promise<ReminderRunResult> => {
      return await $api('/api/reminders/run', {
        method: 'POST',
        headers: authHeaders()
      })
    }

    const getColdClients = async (filters: ColdFilters, page: number): Promise<ColdClientsResponse> => {
      return await $api('/api/reminders/cold', {
        headers: authHeaders(),
        query: { ...filters, page }
      })
    }

    const decideColdClients = async (
      decision: ColdDecision,
      target: ColdTarget
    ): Promise<ColdDecisionResult> => {
      return await $api('/api/reminders/cold/decide', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ decision, ...target })
      })
    }

    const previewColdClients = async (target: ColdTarget): Promise<ColdPreview> => {
      return await $api('/api/reminders/cold/preview', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify(target)
      })
    }

    const closeColdDeals = async (ids: number[]): Promise<{ closed: number, failed: number }> => {
      return await $api('/api/reminders/cold/close', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ ids })
      })
    }

    const handOverColdClients = async (ids: number[]): Promise<{ handed: number, failed: number }> => {
      return await $api('/api/reminders/cold/hand-over', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ ids })
      })
    }

    const scanColdClients = async (): Promise<{ status: string, found?: number, error?: string }> => {
      return await $api('/api/reminders/cold/scan', {
        method: 'POST',
        headers: authHeaders()
      })
    }

    const getToken = async (data: Record<string, unknown>): Promise<{ token: string }> => {
      return await $api('/api/getToken', {
        method: 'POST',
        body: JSON.stringify(data),
      })
    }

    const init = async (b24: B24Frame) => {
      $b24 = b24
      await reinitToken()
    }

    const reinitToken = async () => {
      if ($b24 === null) {
        throw new Error('useApiStore: call init($b24) before reinitToken()')
      }

      const authData = $b24.auth.getAuthData()

      if(authData === false) {
        throw new Error('Some problem with auth. See App logic')
      }

      const user = useUserStore()
      const appSettings = useAppSettingsStore()

      const response = await getToken({
        DOMAIN: withoutTrailingSlash(authData.domain).replace('https://', '').replace('http://', ''),
        PROTOCOL: authData.domain.includes('https://') ? 1 : 0,
        LANG: $b24.getLang(),
        APP_SID: $b24.getAppSid(),
        AUTH_ID: authData.access_token,
        AUTH_EXPIRES: authData.expires_in,
        REFRESH_ID: authData.refresh_token,
        REFRESH_TOKEN: authData.refresh_token,
        member_id: authData.member_id,
        user_id: user.id,
        status: appSettings.status
      })

      tokenJWT.value = response.token
    }

    const listContractCards = (before?: number) => $api<ContractList>('/api/contracts/cards', {
      headers: authHeaders(),
      query: before ? { before } : undefined,
      timeout: 60000,
      retry: 0
    })

    const contractCall = async <T>(itemId: number, path: string, body?: Record<string, unknown>): Promise<T> => {
      const suffix = path === 'card' ? '' : `/${path}`
      return await $api<T>(`/api/contracts/cards/${itemId}${suffix}`, {
        method: body ? 'POST' : 'GET',
        headers: authHeaders(),
        ...(body ? { body } : {}),
        ...(path === 'generate' || path.startsWith('assets/') ? { responseType: 'blob' as const } : {}),
        timeout: path === 'generate' ? 180000 : 60000,
        retry: 0
      }) as T
    }

    // Separate loopback worker: token remains in memory and never replaces portal JWT.
    let localContractToken = ''
    const localContractCall = async <T>(path: string, body?: Record<string, unknown>): Promise<T> => {
      if (!import.meta.dev || String(config.public.contractPrototype) !== '1'
        || !['127.0.0.1', 'localhost'].includes(window.location.hostname)) {
        throw new Error('Local prototype is disabled')
      }
      if (!localContractToken) {
        const session = await $fetch<{ token: string }>('/local-contracts/session', { method: 'POST' })
        localContractToken = session.token
      }
      return await $fetch<T>(`/local-contracts/${path}`, {
        method: body ? 'POST' : 'GET',
        headers: { Authorization: `Bearer ${localContractToken}` },
        ...(body ? { body } : {}),
        timeout: path === 'load' ? 240000 : path === 'generate' ? 180000 : 90000,
        retry: 0,
        ...(path === 'generate' || path.startsWith('assets/') ? { responseType: 'blob' as const } : {})
      }) as T
    }

    return {
      tokenJWT,
      listContractCards,
      contractCall,
      localContractCall,
      isInitTokenJWT,
      checkHealth,
      init,
      getEnum,
      getList,
      postInstall,
      telemetryTest,
      getReminderSettings,
      saveReminderSettings,
      getReminderLogs,
      runReminders,
      getToday,
      getProcessStages,
      getColdClients,
      decideColdClients,
      previewColdClients,
      handOverColdClients,
      closeColdDeals,
      scanColdClients,
    }
  }
)

import {
  Accordion,
  AccordionControl,
  AccordionItem,
  AccordionPanel,
  Button,
  Divider,
  Group,
  Text,
} from '@mantine/core'
import { useMemo, useState, ReactNode } from 'react'
import useSWR, { useSWRConfig } from 'swr'
import { useAtomValue } from 'jotai'
import {
  AddConnectionButton,
  EditConnection,
  ServerHeader,
  SortDropdown,
} from './ViewCommonComponents.tsx'
import { selectedProjectIdAtom } from '@/atoms/global.ts'
import {
  LLMProviderSpec,
  LLMServer,
  LLMServerStatus,
} from '@ihub/utils/types/chat'
import { IHubIconEdit, IHubIconTrash } from '@ihub/utils/icons'
import { buildLLMFields } from './llm-provider-fields.ts'
import { deriveLLMStatus, LLM_STATUS_REFRESH_INTERVAL } from './llm-status.ts'

interface DisplayLLMServerStatusProps {
  icon: ReactNode
}

type LLMSortKey = 'label' | 'provider'

const LLM_SORT_OPTIONS: LLMSortKey[] = ['label', 'provider']

async function fetchJson<T>(url: string): Promise<T> {
  const response = await fetch(url)
  if (!response.ok) {
    throw new Error(`Request to ${url} failed with ${response.status}`)
  }
  return (await response.json()) as T
}

/** Reads the `detail` of an API error response, falling back to a message. */
async function readErrorDetail(response: Response, fallback: string) {
  try {
    const body = await response.json()
    return typeof body?.detail === 'string' ? body.detail : fallback
  } catch {
    return fallback
  }
}

export default function DisplayLLMServerStatus({
  icon,
}: DisplayLLMServerStatusProps) {
  const [sortBy, setSortBy] = useState<string | null>(null)
  const [addLLMServer, setAddLLMServer] = useState<boolean>(false)

  const [isError, setIsError] = useState(false)
  const [errorMsg, setErrorMsg] = useState('')
  const [isSuccess, setIsSuccess] = useState(false)
  const [successMsg, setSuccessMsg] = useState('')

  const [editId, setEditId] = useState<number | null>(null)
  const selectedProjectId = useAtomValue(selectedProjectIdAtom)
  const llmUrl = selectedProjectId
    ? `/api/v1/llm?project_id=${selectedProjectId}`
    : '/api/v1/llm'

  /* Use to manual trigger fetch */
  const { mutate } = useSWRConfig()

  /* Fetch LLM information from server */
  const { data: llms } = useSWR(llmUrl, async (url: string) => {
    const response = await fetch(url)
    if (!response.ok) return [] as LLMServer[]
    return (await response.json()) as LLMServer[]
  })

  /* Providers the backend supports, and the fields each one uses */
  const { data: providers, error: providersError } = useSWR(
    '/api/v1/llm/providers',
    fetchJson<LLMProviderSpec[]>,
  )
  const createFields = useMemo(
    () => buildLLMFields(providers ?? [], 'create'),
    [providers],
  )
  const editFields = useMemo(
    () => buildLLMFields(providers ?? [], 'edit'),
    [providers],
  )
  /* Edit forms keep a retired provider in the select only for servers using it */
  const editFieldsByProvider = useMemo(
    () =>
      Object.fromEntries(
        (providers ?? []).map((provider) => [
          provider.id,
          buildLLMFields(providers ?? [], 'edit', provider.id),
        ]),
      ),
    [providers],
  )

  /* Sort a copy: SWR data is shared and must not be mutated */
  const sortedLLMs = useMemo(() => {
    if (!llms || !LLM_SORT_OPTIONS.includes(sortBy as LLMSortKey)) {
      return llms
    }
    const key = sortBy as LLMSortKey
    return [...llms].sort((a, b) => (a[key] ?? '').localeCompare(b[key] ?? ''))
  }, [llms, sortBy])

  /**
   * Send a request to delete an LLM server.
   * @param llmID LLM server ID.
   */
  async function submitDelete(llmID: number) {
    const response = await fetch(`/api/v1/llm/${llmID}`, {
      method: 'DELETE',
    })

    if (!response.ok) {
      setIsSuccess(false)
      setIsError(true)
      setErrorMsg(
        await readErrorDetail(response, 'Error: LLM server not deleted'),
      )
    } else {
      mutate(llmUrl)
      setIsError(false)
      setIsSuccess(true)
      setSuccessMsg('LLM server deleted')
    }
  }

  return (
    <>
      {/* The form captures its initial values on mount, so wait for the fields. */}
      {providers && (
        <AddConnectionButton
          serverType={'LLM server'}
          handleClick={() => setAddLLMServer(!addLLMServer)}
          fields={createFields}
          url={'/api/v1/llm'}
          expand={addLLMServer}
          buttonLabel='Create new LLM server'
          formTitle='Create new LLM server'
        />
      )}

      {providersError && (
        <Text size='sm' c='red' mx='sm'>
          Unable to load LLM providers. Refresh to try again.
        </Text>
      )}

      {isError && (
        <Text size='sm' c='red' mx='sm'>
          {errorMsg}
        </Text>
      )}
      {isSuccess && (
        <Text size='sm' c='green' mx='sm'>
          {successMsg}
        </Text>
      )}

      <SortDropdown options={LLM_SORT_OPTIONS} setSortBy={setSortBy} />

      <Accordion mx={'sm'} variant='separated' radius={'md'}>
        {sortedLLMs?.map((llm) => (
          <AccordionItem
            mt={0}
            key={`server_type_${llm.id}`}
            value={String(llm.id)}
          >
            <AccordionControl icon={icon}>
              <LLMServerItem server={llm} />
            </AccordionControl>
            <AccordionPanel>
              <Group gap='sm' grow>
                <Button
                  color='var(--mantine-color-red-6)'
                  onClick={() => submitDelete(llm.id as number)}
                  leftSection={<IHubIconTrash size={16} />}
                  size='xs'
                  variant='light'
                  radius={'xl'}
                >
                  Delete
                </Button>
                <Button
                  size='xs'
                  radius={'xl'}
                  variant='light'
                  color='var(--mantine-color-gray-8)'
                  leftSection={<IHubIconEdit size={16} />}
                  onClick={() => setEditId(llm.id as number)}
                >
                  Edit
                </Button>
              </Group>

              <Divider my='sm' />
              <Text size='sm'>
                Provider:{' '}
                {providers?.find((provider) => provider.id === llm.provider)
                  ?.label ?? llm.provider}
              </Text>
              <Text size='sm'>Model: {llm.model}</Text>
              {llm.api_version && (
                <Text size='sm'>Version: {llm.api_version}</Text>
              )}
              {llm.deployment_name && (
                <Text size='sm'>Deployment: {llm.deployment_name}</Text>
              )}
            </AccordionPanel>
            {providers && editId && editId === (llm.id as number) && (
              <AccordionPanel>
                <EditConnection
                  serverType={'LLM server'}
                  handleClick={() => setEditId(null)}
                  fields={editFieldsByProvider[llm.provider] ?? editFields}
                  url={'/api/v1/llm/' + editId}
                  currentValues={llm}
                  onSuccess={() => {
                    mutate(llmUrl)
                    mutate(`/api/v1/llm/${llm.id}/status`)
                  }}
                />
              </AccordionPanel>
            )}
          </AccordionItem>
        ))}
      </Accordion>
    </>
  )
}

/**
 * helper component for each server
 */
interface LLMServerItemProps {
  server: LLMServer
}

function LLMServerItem({ server }: LLMServerItemProps) {
  /* The backend probes the server: reachable, key accepted, model present. */
  const { data, error } = useSWR(
    `/api/v1/llm/${server.id}/status`,
    fetchJson<LLMServerStatus>,
    {
      refreshInterval: LLM_STATUS_REFRESH_INTERVAL,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  )
  const { status, tooltip } = deriveLLMStatus(data, error)

  return (
    <>
      <ServerHeader
        url={`${server.url}`}
        label={server.label}
        status={status}
        statusTooltip={tooltip}
      />
    </>
  )
}

# LLM Servers

An LLM server supplies the model used by a custom iHub agent. Configure the
model before creating the agent.

## Supported providers

iHub currently offers:

- **Ollama**
- **Azure OpenAI**
- **OpenAI Compatible API**, for any server that implements the OpenAI chat
  API, such as vLLM, LM Studio, llama.cpp, LiteLLM, or OpenRouter

## Add a server

1. Open **LLM Servers**.
2. Select **Create new LLM server**.
3. Choose a **LLM Provider**. The form then shows the fields that provider
   uses:

| Field | Ollama | Azure OpenAI | OpenAI Compatible API |
| --- | --- | --- | --- |
| Name | Required | Required | Required |
| URL | Required | Required | Required (**Base URL**) |
| Model | Required | Required | Required |
| API Key | Not shown | Required | Optional |
| API Version | Not shown | Required | Not shown |
| Deployment Name | Not shown | Required | Not shown |

For **OpenAI Compatible API**, enter the full base URL including the version
path, for example `http://host:8000/v1`. Leave **API Key** blank for servers
that do not require one. The URL is called from the iHub server, so
`localhost` means the server container, not your browser.

4. Submit the form.
5. Open **Agents** and select the new model while creating or editing a custom
   agent.

Use the exact model, deployment, and API-version values provided by the LLM
service owner.

## Manage a server

Expand a server to review its provider and model, edit its fields, or delete
it. A blank secret field during edit preserves the stored API key. Use the sort
menu to order servers by name or provider.

Changing a server's provider clears the stored values the new provider does not
use, such as an Azure API version or deployment name.

Deleting an LLM server makes custom agents that reference it unavailable.

## Status badge

Each server shows a badge that iHub refreshes about once a minute. The check
sends one read-only request to the server's model list, so it costs no tokens.
Hover over the badge for details.

| Badge | Meaning |
| --- | --- |
| **CONNECTED** | The server answered, accepted the API key, and lists the model. |
| **WARNING** | The server answered, but the model is not installed or listed, or the server returned no model list to check. |
| **FAILED** | The server could not be reached, rejected the API key, or the URL or settings are wrong. |
| **UNAVAILABLE** | iHub could not run the check. This says nothing about the server. |
| **CONNECTING** | The first check is still running. |

For Azure OpenAI the check confirms the endpoint, API key, and API version. It
does not verify the deployment name. The check never sends a prompt, so a
CONNECTED server can still fail on a real request, for example because of a
quota or a model that cannot chat.

## Who can change a server

- A server in a project follows that project. Anyone who can view the project
  can see the server and its status; changing or deleting it needs edit access
  to the project.
- A global server (created with no project selected) is visible to everyone, but
  only the person who created it can change or delete it. Servers created
  before owners were recorded have no owner and cannot be changed in the UI;
  an administrator can assign an owner in the database.
- A project server cannot be turned into a global one.

## Troubleshooting

### The server is listed but an agent fails

A CONNECTED badge does not send a test prompt to the model. Confirm the model
name, credentials, and Azure deployment details directly with the service owner.

### The badge shows FAILED or WARNING

Hover over the badge for the reason. The check runs from the iHub server, so a
URL that works in your browser may still be unreachable from the server.

### The model is absent from the agent form

Confirm that the LLM was created in the current project context, then reopen
the custom-agent form.

### An OpenAI-compatible request fails

Check that the URL is the full base URL including the version path (usually
ending in `/v1`) and that it is reachable from the iHub server. Confirm the
model name exactly as the server reports it.

### An Azure request fails

Check both **API Version** and **Deployment Name**. They identify different
parts of the Azure deployment and are both required by the form.

## Related guides

- [AI Agents](configuration/agents.md)
- [Chat](applications/chat.md)
- [Configuration Overview](configuration/overview.md)

// A minimal MCP agent for the browser E2E: Streamable HTTP, JSON responses,
// one project-bound token. It talks to the backend directly, the way Claude
// Code would, while Playwright drives the browser.

export class Agent {
  constructor(backendUrl, token) {
    this.url = `${backendUrl}/mcp/`;
    this.headers = {
      Accept: "application/json, text/event-stream",
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    };
    this.nextId = 1;
  }

  async connect() {
    const res = await fetch(this.url, {
      method: "POST",
      headers: this.headers,
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: this.nextId++,
        method: "initialize",
        params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "e2e", version: "1" } },
      }),
    });
    if (!res.ok) throw new Error(`initialize failed: ${res.status} ${await res.text()}`);
    this.headers["mcp-session-id"] = res.headers.get("mcp-session-id");
    return this;
  }

  /** Returns the tool's result; throws with the error text when the tool fails. */
  async tool(name, args = {}) {
    const res = await fetch(this.url, {
      method: "POST",
      headers: this.headers,
      body: JSON.stringify({ jsonrpc: "2.0", id: this.nextId++, method: "tools/call", params: { name, arguments: args } }),
    });
    const text = await res.text();
    const line = text.startsWith("{") ? text : text.split("\n").find((l) => l.startsWith("data:"))?.slice(5);
    const result = JSON.parse(line).result;
    if (result.isError) {
      const error = new Error(result.content[0].text);
      error.toolError = true;
      throw error;
    }
    let value = result.structuredContent;
    if (value && Object.keys(value).length === 1 && "result" in value) value = value.result;
    if (value === undefined) value = result.content[0].text;
    if (typeof value === "string") {
      try {
        return JSON.parse(value);
      } catch {
        return value;
      }
    }
    return value;
  }

  request(secretId, method, reason, host = "api.github.com") {
    return this.tool("forge_request_secret", { secret_id: secretId, method, host, reason, methods: ["GET"] });
  }
}

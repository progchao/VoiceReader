// VoiceReader OpenCode integration
export const VoiceReader = async ({ client }) => ({
  async event({ event }) {
    if (event.type !== "session.idle") return;
    try {
      const id = event.properties.sessionID;
      const session = (await client.session.get({ path: { id } })).data;
      if (!session || session.parentID) return;

      const messages = (await client.session.messages({ path: { id }, query: { limit: 4 } })).data;
      const latest = messages?.reduce((current, message) => {
        if (!current || message.info.time.created >= current.info.time.created) return message;
        return current;
      }, null);
      if (latest?.info.role !== "assistant" || latest.info.error ||
          !["stop", "length"].includes(latest.info.finish)) return;
      const text = latest.parts.filter(part => part.type === "text" && !part.synthetic)
        .map(part => part.text).join("\n");
      if (!text.trim()) return;

      await fetch("http://127.0.0.1:18765/api/integrations/reply", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "opencode-v1", text, message_id: latest.info.id }),
        signal: AbortSignal.timeout(1200),
        redirect: "error",
      });
    } catch {
      // A closed VoiceReader or a missing session must not affect OpenCode.
    }
  },
});

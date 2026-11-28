// VoiceReader OpenCode integration
// OpenCode 2.x documents this server plugin shape via Plugin.define.
export default {
  id: "voicereader",
  setup(ctx) {
    const stop = new AbortController();

    async function forwardCompletedReplies() {
      for await (const event of ctx.event.subscribe({
        types: ["session.execution.succeeded"],
        signal: stop.signal,
      })) {
        try {
          const { sessionID } = event.data;
          if ((await ctx.session.get({ sessionID })).parentID) continue;

          const messages = await ctx.session.context({ sessionID });
          let index = messages.length - 1;
          if (messages[index]?.type === "idle") index--;
          for (; index >= 0; index--) {
            const message = messages[index];
            if (["user", "idle"].includes(message.type)) break;
            if (message.type !== "assistant") continue;
            if (!["stop", "length"].includes(message.finish)) break;
            const text = message.content
              .filter(part => part.type === "text")
              .map(part => part.text)
              .join("\n");
            if (text.trim()) {
              await fetch("http://127.0.0.1:18765/api/integrations/reply", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ provider: "opencode", text, message_id: message.id }),
                signal: AbortSignal.timeout(1200),
                redirect: "error",
              });
            }
            break;
          }
        } catch {
          // A closed VoiceReader or a missing session must not affect OpenCode.
        }
      }
    }

    void forwardCompletedReplies().catch(() => {});
    return () => stop.abort();
  },
};

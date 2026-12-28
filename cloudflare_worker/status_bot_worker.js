// Apex Archive — 24/7 Serverless Telegram Status Bot (/check & /chack)
// Cloudflare Worker webhook handler (hikmah-archive-status-bot style)

export default {
  async fetch(request, env) {
    if (request.method === "GET") {
      return new Response(
        JSON.stringify({ ok: true, service: "apex-archive-status-bot", commands: ["/check", "/chack", "/status"] }),
        { headers: { "content-type": "application/json" } }
      );
    }
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }

    try {
      const update = await request.json();
      const msg = update.message || update.edited_message;
      if (!msg || !msg.text) return new Response("OK");

      const chatId = String(msg.chat.id);
      const allowedChat = env.TELEGRAM_CHAT_ID ? String(env.TELEGRAM_CHAT_ID) : "";
      if (allowedChat && chatId !== allowedChat) {
        return new Response("OK");
      }

      const cmd = msg.text.trim().split(/\s+/)[0].toLowerCase().replace(/@\w+$/, "");
      if (cmd === "/check" || cmd === "/chack" || cmd === "/status" || cmd === "/start") {
        const text = await buildStatusReport(env);
        await sendTelegram(env.TELEGRAM_BOT_TOKEN, chatId, text);
      }
      return new Response("OK");
    } catch (err) {
      return new Response("OK");
    }
  },
};

async function sendTelegram(botToken, chatId, html) {
  await fetch(`https://api.telegram.org/bot${botToken}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      chat_id: chatId,
      text: html,
      parse_mode: "HTML",
      disable_web_page_preview: true,
    }),
  });
}

async function buildStatusReport(env) {
  const repo = env.GITHUB_REPO || "mdshanto12383-boop/Apex-Archive";
  const nowBd = new Date(Date.now() + 6 * 3600 * 1000).toISOString().replace("T", " ").slice(0, 16) + " BST";

  let ghLine = "⚠️ Unknown";
  if (env.GITHUB_TOKEN) {
    try {
      const r = await fetch(`https://api.github.com/repos/${repo}/actions/runs?per_page=5`, {
        headers: {
          Authorization: `Bearer ${env.GITHUB_TOKEN}`,
          "User-Agent": "apex-archive-status-bot",
          Accept: "application/vnd.github+json",
        },
      });
      if (r.ok) {
        const data = await r.json();
        const runs = data.workflow_runs || [];
        if (runs.length === 0) {
          ghLine = "✅ Ready (no runs yet)";
        } else {
          const latest = runs[0];
          const icon = latest.status === "in_progress" ? "⏳" : latest.conclusion === "success" ? "✅" : "❌";
          ghLine = `${icon} ${latest.name}: <code>${latest.conclusion || latest.status}</code>`;
        }
      } else {
        ghLine = `❌ HTTP ${r.status}`;
      }
    } catch {
      ghLine = "❌ Reach error";
    }
  }

  let sbLine = "⚠️ Not configured";
  if (env.SUPABASE_URL && env.SUPABASE_SERVICE_ROLE_KEY) {
    try {
      const r = await fetch(`${env.SUPABASE_URL.replace(/\/$/, "")}/rest/v1/videos?select=id,language,youtube_status,facebook_status,facebook_comment_status&order=created_at.desc&limit=14`, {
        headers: {
          apikey: env.SUPABASE_SERVICE_ROLE_KEY,
          Authorization: `Bearer ${env.SUPABASE_SERVICE_ROLE_KEY}`,
        },
      });
      if (r.ok) {
        const rows = await r.json();
        const ytOk = rows.filter((x) => x.youtube_status === "scheduled" || x.youtube_status === "published").length;
        const fbOk = rows.filter((x) => x.facebook_status === "published").length;
        sbLine = `✅ Online (latest 14: YT ${ytOk}, FB ${fbOk})`;
      } else {
        sbLine = `❌ HTTP ${r.status}`;
      }
    } catch {
      sbLine = "❌ Reach error";
    }
  }

  let cronLine = "⚠️ Not configured";
  if (env.CRONJOB_API_KEY) {
    try {
      const r = await fetch("https://api.cron-job.org/jobs", {
        headers: { Authorization: `Bearer ${env.CRONJOB_API_KEY}` },
      });
      if (r.ok) {
        const d = await r.json();
        const jobs = d.jobs || [];
        const active = jobs.filter((j) => j.enabled).length;
        cronLine = `✅ ${active}/${jobs.length} active`;
      } else {
        cronLine = `❌ HTTP ${r.status}`;
      }
    } catch {
      cronLine = "❌ Reach error";
    }
  }

  return [
    `🛰 <b>Apex Archive — Live Status</b>`,
    `🕒 <code>${nowBd}</code>`,
    ``,
    `• <b>GitHub Factory:</b> ${ghLine}`,
    `• <b>Supabase DB:</b> ${sbLine}`,
    `• <b>cron-job.org:</b> ${cronLine}`,
    `• <b>Repo:</b> <a href="https://github.com/${repo}">${repo}</a>`,
    ``,
    `<i>Commands: /check • /chack • /status</i>`,
  ].join("\n");
}

#!/usr/bin/env node
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ErrorCode,
  ListToolsRequestSchema,
  McpError,
} from "@modelcontextprotocol/sdk/types.js";

import axios from "axios";
import FormData from "form-data";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const BASE_URL = (process.env.TWIKIT_BASE_URL || "http://127.0.0.1:8002").replace(/\/+$/, "");
const TELEGRAM_BOT_TOKEN = process.env.TELEGRAM_BOT_TOKEN;
const TELEGRAM_CHAT_ID = process.env.TELEGRAM_CHAT_ID;

// In many MCP hosts, process.cwd() is NOT the project directory.
// Resolve relative paths against repo root (two levels up from this file).
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = process.env.TWIKIT_REPO_ROOT
  ? path.resolve(process.env.TWIKIT_REPO_ROOT)
  : path.resolve(__dirname, "..", "..");

function toInt(v, fallback) {
  const n = Number.parseInt(String(v), 10);
  return Number.isFinite(n) ? n : fallback;
}

async function fetchJson(apiPath, params = {}, { timeoutMs = 120000 } = {}) {
  const url = new URL(BASE_URL + apiPath);
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null) continue;
    url.searchParams.set(k, String(v));
  }

  const controller = new AbortController();
  const t = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, {
      method: "GET",
      headers: { accept: "application/json" },
      signal: controller.signal,
    });
    const text = await resp.text();
    let json;
    try {
      json = JSON.parse(text);
    } catch {
      throw new Error(`Non-JSON response (${resp.status}): ${text.slice(0, 500)}`);
    }
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}: ${JSON.stringify(json).slice(0, 800)}`);
    }
    return json;
  } finally {
    clearTimeout(t);
  }
}

function ensureFileExists(filePath) {
  if (typeof filePath !== "string" || !filePath.trim()) {
    throw new Error("file_path is required");
  }
  const abs = path.isAbsolute(filePath) ? filePath : path.resolve(REPO_ROOT, filePath);
  if (!fs.existsSync(abs)) {
    throw new Error(`File not found: ${abs}`);
  }
  const stat = fs.statSync(abs);
  if (!stat.isFile()) {
    throw new Error(`Not a file: ${abs}`);
  }
  return abs;
}

async function telegramSendMedia({
  botToken,
  method,
  chatId,
  fieldName,
  filePath,
  caption,
  parseMode,
  disableNotification,
  extraFormFields,
  thumbnailPath,
}) {
  if (!botToken) throw new Error("Missing TELEGRAM_BOT_TOKEN (set in MCP env)");
  if (!chatId) throw new Error("Missing chat_id (pass arg or set TELEGRAM_CHAT_ID env)");

  const abs = ensureFileExists(filePath);
  const form = new FormData();
  form.append("chat_id", String(chatId));
  form.append(fieldName, fs.createReadStream(abs));

  // Optional thumbnail for video (Telegram expects multipart field name: thumbnail)
  if (thumbnailPath) {
    const thumbAbs = ensureFileExists(thumbnailPath);
    form.append('thumbnail', fs.createReadStream(thumbAbs));
  }
  if (caption) form.append("caption", String(caption));
  if (parseMode) form.append("parse_mode", String(parseMode));
  if (disableNotification !== undefined)
    form.append("disable_notification", disableNotification ? "true" : "false");

  if (extraFormFields && typeof extraFormFields === 'object') {
    for (const [k, v] of Object.entries(extraFormFields)) {
      if (v === undefined || v === null) continue;
      form.append(String(k), String(v));
    }
  }

  const url = `https://api.telegram.org/bot${botToken}/${method}`;
  const resp = await axios.post(url, form, {
    headers: form.getHeaders(),
    maxBodyLength: Infinity,
    maxContentLength: Infinity,
    timeout: 120000,
    validateStatus: () => true,
  });

  if (resp.status < 200 || resp.status >= 300) {
    throw new Error(`Telegram HTTP ${resp.status}: ${JSON.stringify(resp.data).slice(0, 1200)}`);
  }
  if (!resp.data?.ok) {
    throw new Error(`Telegram API error: ${JSON.stringify(resp.data).slice(0, 1200)}`);
  }
  return resp.data;
}

async function telegramSendVideo({ botToken, chatId, videoPath, caption, parseMode, disableNotification, thumbnailPath }) {
  // supports_streaming makes Telegram show an inline player when the video/container is suitable.
  // (Telegram may still require partial download/buffering depending on client settings.)
  return telegramSendMedia({
    botToken,
    method: "sendVideo",
    chatId,
    fieldName: "video",
    filePath: videoPath,
    caption,
    parseMode,
    disableNotification,
    thumbnailPath,
    extraFormFields: {
      supports_streaming: "true",
    },
  });
}

async function telegramSendPhoto({ botToken, chatId, photoPath, caption, parseMode, disableNotification }) {
  return telegramSendMedia({
    botToken,
    method: "sendPhoto",
    chatId,
    fieldName: "photo",
    filePath: photoPath,
    caption,
    parseMode,
    disableNotification,
  });
}

const server = new Server(
  { name: "twikit-skills", version: "0.1.1" },
  { capabilities: { tools: {} } }
);

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    {
      name: "twikit_ping",
      description: "Check if twikit_http_server is reachable and return its root JSON",
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
    },
    {
      name: "twikit_search",
      description: "Search tweets via twikit_http_server /api/search",
      inputSchema: {
        type: "object",
        properties: {
          q: { type: "string", description: "Search query, e.g. filter:media or @username" },
          query: { type: "string", description: "Alias of q (compat)." },
          type: { type: "string", description: "Search type/product (Latest, Top, ...)", default: "Latest" },
          count: { type: "integer", description: "How many tweets to return", default: 20, minimum: 1, maximum: 200 }
        },
        required: [],
        additionalProperties: false
      }
    },
    {
      name: "twikit_user_info",
      description: "Get user info by screen_name via /api/user/info",
      inputSchema: {
        type: "object",
        properties: {
          username: { type: "string", description: "Screen name without @" },
        },
        required: ["username"],
        additionalProperties: false,
      },
    },
    {
      name: "twikit_user_tweets",
      description: "Get user's tweets via /api/user/tweets",
      inputSchema: {
        type: "object",
        properties: {
          username: { type: "string", description: "Screen name without @" },
          count: { type: "integer", description: "How many tweets", default: 20, minimum: 1, maximum: 200 },
        },
        required: ["username"],
        additionalProperties: false,
      },
    },
    {
      name: "twikit_trends",
      description: "Get trends via /api/trends",
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
    },
    {
      name: "twikit_download_tweet",
      description: "Download tweet media by tweet_id via /api/download/tweet",
      inputSchema: {
        type: "object",
        properties: {
          tweet_id: { type: "string", description: "Tweet ID" },
          output_dir: { type: "string", description: "Output directory on server machine", default: "./downloads" },
        },
        required: ["tweet_id"],
        additionalProperties: false,
      },
    },
    {
      name: "twikit_download_user",
      description: "Download user's media via /api/download/user",
      inputSchema: {
        type: "object",
        properties: {
          username: { type: "string", description: "Screen name without @" },
          count: { type: "integer", description: "Max media tweets to check", default: 20, minimum: 1, maximum: 200 },
          output_dir: { type: "string", description: "Output directory", default: "./downloads" },
        },
        required: ["username"],
        additionalProperties: false,
      },
    },

    {
      name: "telegram_send_video",
      description: "Send a local video file to Telegram via Bot API. Requires TELEGRAM_BOT_TOKEN env (and optional TELEGRAM_CHAT_ID).",
      inputSchema: {
        type: "object",
        properties: {
          chat_id: { type: "string", description: "Target chat_id. If omitted, TELEGRAM_CHAT_ID env will be used." },
          file_path: { type: "string", description: "Local path to mp4." },
          caption: { type: "string", description: "Optional caption" },
          parse_mode: { type: "string", description: "Optional parse_mode: MarkdownV2 | HTML" },
          disable_notification: { type: "boolean", description: "Send silently" },
          thumbnail_path: { type: "string", description: "Optional local path to video thumbnail (jpg/png)." },
        },
        required: ["file_path"],
        additionalProperties: false,
      },
    },
    {
      name: "telegram_send_photo",
      description: "Send a local image file to Telegram via Bot API. Requires TELEGRAM_BOT_TOKEN env (and optional TELEGRAM_CHAT_ID).",
      inputSchema: {
        type: "object",
        properties: {
          chat_id: { type: "string", description: "Target chat_id. If omitted, TELEGRAM_CHAT_ID env will be used." },
          file_path: { type: "string", description: "Local path to image (jpg/png/webp/gif)." },
          caption: { type: "string", description: "Optional caption" },
          parse_mode: { type: "string", description: "Optional parse_mode: MarkdownV2 | HTML" },
          disable_notification: { type: "boolean", description: "Send silently" },
        },
        required: ["file_path"],
        additionalProperties: false,
      },
    },
  ],
}));

server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const name = request.params.name;
  const args = request.params.arguments ?? {};

  try {
    switch (name) {
      case "twikit_ping": {
        const j = await fetchJson("/", {}, { timeoutMs: 10000 });
        return { content: [{ type: "text", text: JSON.stringify(j, null, 2) }] };
      }
      case "twikit_search": {
        const q =
          (typeof args.q === "string" && args.q.trim() ? args.q.trim() : "") ||
          (typeof args.query === "string" && args.query.trim() ? args.query.trim() : "");
        if (!q) {
          throw new McpError(ErrorCode.InvalidParams, "q (or query) is required");
        }
        const count = toInt(args.count ?? 20, 20);
        const type = typeof args.type === "string" ? args.type : "Latest";
        const j = await fetchJson("/api/search", { q, type, count }, { timeoutMs: 30000 });
        return { content: [{ type: "text", text: JSON.stringify(j, null, 2) }] };
      }
      case "twikit_user_info": {
        if (typeof args.username !== "string" || !args.username.trim()) {
          throw new McpError(ErrorCode.InvalidParams, "username is required");
        }
        const j = await fetchJson("/api/user/info", { username: args.username }, { timeoutMs: 30000 });
        return { content: [{ type: "text", text: JSON.stringify(j, null, 2) }] };
      }
      case "twikit_user_tweets": {
        if (typeof args.username !== "string" || !args.username.trim()) {
          throw new McpError(ErrorCode.InvalidParams, "username is required");
        }
        const count = toInt(args.count ?? 20, 20);
        const j = await fetchJson("/api/user/tweets", { username: args.username, count }, { timeoutMs: 30000 });
        return { content: [{ type: "text", text: JSON.stringify(j, null, 2) }] };
      }
      case "twikit_trends": {
        const j = await fetchJson("/api/trends", {}, { timeoutMs: 30000 });
        return { content: [{ type: "text", text: JSON.stringify(j, null, 2) }] };
      }
      case "twikit_download_tweet": {
        if (typeof args.tweet_id !== "string" || !args.tweet_id.trim()) {
          throw new McpError(ErrorCode.InvalidParams, "tweet_id is required");
        }
        const output_dir = typeof args.output_dir === "string" && args.output_dir.trim() ? args.output_dir : "./downloads";
        const j = await fetchJson("/api/download/tweet", { tweet_id: args.tweet_id, output_dir }, { timeoutMs: 120000 });
        return { content: [{ type: "text", text: JSON.stringify(j, null, 2) }] };
      }
      case "twikit_download_user": {
        if (typeof args.username !== "string" || !args.username.trim()) {
          throw new McpError(ErrorCode.InvalidParams, "username is required");
        }
        const count = toInt(args.count ?? 20, 20);
        const output_dir = typeof args.output_dir === "string" && args.output_dir.trim() ? args.output_dir : "./downloads";
        const j = await fetchJson("/api/download/user", { username: args.username, count, output_dir }, { timeoutMs: 120000 });
        return { content: [{ type: "text", text: JSON.stringify(j, null, 2) }] };
      }

      case "telegram_send_video": {
        const file_path = args.file_path;
        if (typeof file_path !== "string" || !file_path.trim()) {
          throw new McpError(ErrorCode.InvalidParams, "file_path is required");
        }
        const chat_id = typeof args.chat_id === "string" && args.chat_id.trim() ? args.chat_id : TELEGRAM_CHAT_ID;
        const caption = typeof args.caption === "string" ? args.caption : undefined;
        const parse_mode = typeof args.parse_mode === "string" ? args.parse_mode : undefined;
        const disable_notification = typeof args.disable_notification === "boolean" ? args.disable_notification : undefined;
        const thumbnail_path = typeof args.thumbnail_path === "string" && args.thumbnail_path.trim() ? args.thumbnail_path : undefined;

        const resp = await telegramSendVideo({
          botToken: TELEGRAM_BOT_TOKEN,
          chatId: chat_id,
          videoPath: file_path,
          caption,
          parseMode: parse_mode,
          disableNotification: disable_notification,
          thumbnailPath: thumbnail_path,
        });
        return { content: [{ type: "text", text: JSON.stringify(resp, null, 2) }] };
      }

      case "telegram_send_photo": {
        const file_path = args.file_path;
        if (typeof file_path !== "string" || !file_path.trim()) {
          throw new McpError(ErrorCode.InvalidParams, "file_path is required");
        }
        const chat_id = typeof args.chat_id === "string" && args.chat_id.trim() ? args.chat_id : TELEGRAM_CHAT_ID;
        const caption = typeof args.caption === "string" ? args.caption : undefined;
        const parse_mode = typeof args.parse_mode === "string" ? args.parse_mode : undefined;
        const disable_notification = typeof args.disable_notification === "boolean" ? args.disable_notification : undefined;

        const resp = await telegramSendPhoto({
          botToken: TELEGRAM_BOT_TOKEN,
          chatId: chat_id,
          photoPath: file_path,
          caption,
          parseMode: parse_mode,
          disableNotification: disable_notification,
        });
        return { content: [{ type: "text", text: JSON.stringify(resp, null, 2) }] };
      }

      default:
        throw new McpError(ErrorCode.MethodNotFound, `Unknown tool: ${name}`);
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    return { content: [{ type: "text", text: msg }], isError: true };
  }
});

server.onerror = (error) => console.error("[MCP Error]", error);

process.on("SIGINT", async () => {
  await server.close();
  process.exit(0);
});

const transport = new StdioServerTransport();
await server.connect(transport);
console.error(`twikit-skills MCP server running. TWIKIT_BASE_URL=${BASE_URL}`);

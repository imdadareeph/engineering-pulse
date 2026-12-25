import { NextResponse } from "next/server";
import { groundedReply, type ChatType, CHAT_TYPES } from "../../lib/chat";
import { demoDrift, demoRadar, loadDriftOrDemo, loadRadarOrDemo } from "../../lib/reports";

export const dynamic = "force-dynamic";

function asChatType(value: unknown): ChatType {
  if (typeof value === "string" && (CHAT_TYPES as readonly string[]).includes(value)) {
    return value as ChatType;
  }
  return "Research";
}

export async function POST(request: Request) {
  let body: { message?: unknown; chatType?: unknown } = {};
  try {
    body = (await request.json()) as { message?: unknown; chatType?: unknown };
  } catch {
    return NextResponse.json({ detail: "Send a JSON body with a message." }, { status: 400 });
  }
  const message = typeof body.message === "string" ? body.message.trim() : "";
  if (!message) {
    return NextResponse.json({ detail: "Type a question before sending." }, { status: 400 });
  }
  const chatType = asChatType(body.chatType);
  try {
    const [radar, drift] = await Promise.all([loadRadarOrDemo("30"), loadDriftOrDemo("30")]);
    const reply = groundedReply(message, chatType, radar.briefing, drift.report);
    return NextResponse.json({
      ...reply,
      live: radar.live || drift.live,
    });
  } catch {
    const reply = groundedReply(message, chatType, demoRadar(), demoDrift());
    return NextResponse.json({ ...reply, live: false });
  }
}

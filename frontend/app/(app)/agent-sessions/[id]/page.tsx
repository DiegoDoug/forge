"use client";

import { useParams } from "next/navigation";

import { SessionDetail } from "@/features/agent-sessions/session-detail";

export default function AgentSessionPage() {
  const { id } = useParams<{ id: string }>();
  return <SessionDetail key={id} sessionId={id} />;
}

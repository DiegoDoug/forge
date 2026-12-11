"use client";

import { ToolCard } from "@/components/tool-card";
import { ProviderList } from "@/features/model-playground/provider-list";

/** API keys for the model providers Project AI runs on (formerly on Model Playground). */
export function AiProvidersCard() {
  return (
    <ToolCard id="ai-providers" title="AI providers" description="API keys Project AI uses. Stored encrypted with your master key.">
      <ProviderList />
    </ToolCard>
  );
}

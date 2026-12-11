"use client";

import { createContext, useContext } from "react";

/**
 * What a tool page hands the one tool it renders: the starting value for the
 * tool's main text input (a Home hand-off, or the registry example after "Try
 * an example"), and whether the tool is standalone, so ToolCard drops its own
 * title (the page header already shows it).
 */
interface ToolPageContextValue {
  initial?: string;
  standalone: boolean;
}

const ToolPageContext = createContext<ToolPageContextValue>({ standalone: false });

export function ToolPageProvider({ initial, children }: { initial?: string; children: React.ReactNode }) {
  return <ToolPageContext.Provider value={{ initial, standalone: true }}>{children}</ToolPageContext.Provider>;
}

/** The tool's starting text: the page's hand-off or example when there is one, else the tool's own default. */
export function useToolInput(fallback: string): string {
  return useContext(ToolPageContext).initial ?? fallback;
}

export function useStandaloneTool(): boolean {
  return useContext(ToolPageContext).standalone;
}

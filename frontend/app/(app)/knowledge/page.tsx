"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";

import { legacyRedirect } from "@/features/notes/space";

// M2 (docs/designs/forge-front-door.md): Knowledge now lives in the Notes
// space. Old links land there with their filters; a search query is dropped
// so it never moves into a new URL.
function Redirect() {
  const router = useRouter();
  const params = useSearchParams();
  useEffect(() => {
    router.replace(legacyRedirect("knowledge", new URLSearchParams(params.toString())));
  }, [router, params]);
  return null;
}

export default function KnowledgeRedirect() {
  return (
    <Suspense>
      <Redirect />
    </Suspense>
  );
}

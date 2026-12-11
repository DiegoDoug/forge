"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";

import { legacyRedirect } from "@/lib/tool-registry";

// M1 (docs/designs/forge-front-door.md): the Converter page's tools now live
// on /tools. Old bookmarks land there. A client page rather than a
// next.config redirect so the one-time "where did it go" notice can show.
function Redirect() {
  const router = useRouter();
  const params = useSearchParams();
  useEffect(() => {
    router.replace(legacyRedirect("converters", params.get("tab")));
  }, [router, params]);
  return null;
}

export default function ConvertersRedirect() {
  return (
    <Suspense>
      <Redirect />
    </Suspense>
  );
}

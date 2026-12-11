"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";

import { legacyRedirect } from "@/lib/tool-registry";

// M1 (docs/designs/forge-front-door.md): the Developer Toolkit's tools now live
// on /tools. Old bookmarks land there, on the category their `?tab=` named.
// A client page rather than a next.config redirect so the one-time "where did
// it go" notice can show.
function Redirect() {
  const router = useRouter();
  const params = useSearchParams();
  useEffect(() => {
    router.replace(legacyRedirect("developer-toolkit", params.get("tab")));
  }, [router, params]);
  return null;
}

export default function DeveloperToolkitRedirect() {
  return (
    <Suspense>
      <Redirect />
    </Suspense>
  );
}

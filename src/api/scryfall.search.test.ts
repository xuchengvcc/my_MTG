import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchImageBlobData, searchCards } from "@/api/scryfall";
import { setConfiguredCacheBase, setRelayCacheBase } from "@/lib/lanCache";

vi.mock("@/lib/platformFetch", () => ({
  platformFetch: (...args: Parameters<typeof fetch>) => globalThis.fetch(...args),
}));
vi.mock("@/platform", () => ({ getPlatformType: () => "web" }));
vi.mock("@/lib/cardGlintAssetCache", () => ({
  cachedCardGlintAsset: vi.fn(async () => undefined),
  offlineCacheAvailable: () => false,
}));
vi.mock("@/lib/scryfallImageSource", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/scryfallImageSource")>();
  return { ...actual, loadScryfallImage: vi.fn() };
});
vi.mock("@/lib/localCardRecords", () => ({
  localCardNames: vi.fn(async () => null),
  localCardRecord: vi.fn(async () => null),
  localCardRecords: vi.fn(async () => new Map()),
  localRulings: vi.fn(async () => null),
  localSets: vi.fn(async () => null),
}));
vi.mock("@/lib/scryfallAssets", () => ({
  scryfallAssetUrl: (url: string) => url,
  scryfallAssetsMirrored: false,
}));
vi.mock("@/api/scryfallBatch", () => ({
  enqueueCardLookup: vi.fn(),
  matchesIdentifier: vi.fn(),
  normalizeIdentifierForRequest: vi.fn(),
}));

describe("Scryfall localized-name search", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setConfiguredCacheBase(null);
    setRelayCacheBase(null);
  });

  it("searches all print languages for a typed card name", async () => {
    let requestedUrl = "";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL | Request) => {
        requestedUrl = String(input);
        return new Response(
          JSON.stringify({ object: "list", total_cards: 0, has_more: false, data: [] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    await searchCards("Fulmine");

    expect(new URL(requestedUrl).searchParams.get("q")).toBe("Fulmine lang:any");
  });

  it("preserves an explicit Scryfall language filter", async () => {
    let requestedUrl = "";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL | Request) => {
        requestedUrl = String(input);
        return new Response(
          JSON.stringify({ object: "list", total_cards: 0, has_more: false, data: [] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    await searchCards("Lightning Bolt lang:it");

    expect(new URL(requestedUrl).searchParams.get("q")).toBe("Lightning Bolt lang:it");
  });

  it("preserves language aliases and negated filters inside groups", async () => {
    let requestedUrl = "";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL | Request) => {
        requestedUrl = String(input);
        return new Response(
          JSON.stringify({ object: "list", total_cards: 0, has_more: false, data: [] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    await searchCards("Lightning Bolt (language:it or -lang:es)");

    expect(new URL(requestedUrl).searchParams.get("q")).toBe(
      "Lightning Bolt (language:it or -lang:es)",
    );
  });

  it("falls back from the deployed mirror to relay for card art", async () => {
    const url = "https://cards.scryfall.io/border_crop/front/a/b/card.jpg";
    setConfiguredCacheBase("https://static.example/mymtg");
    setRelayCacheBase("https://relay.example/card-cache");
    const requested: string[] = [];
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL | Request) => {
        requested.push(String(input));
        if (requested.length === 1) return new Response("missing", { status: 403 });
        return new Response(new Blob(["image"], { type: "image/jpeg" }), { status: 200 });
      }),
    );

    const result = await fetchImageBlobData(url);

    expect(await result.text()).toBe("image");
    expect(requested).toEqual([
      "https://static.example/mymtg/scryfall-img/border_crop/front/a/b/card.jpg",
      "https://relay.example/card-cache/scryfall-img/border_crop/front/a/b/card.jpg",
    ]);
    errors.mockRestore();
  });
});

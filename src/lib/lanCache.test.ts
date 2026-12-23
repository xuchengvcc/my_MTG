import { afterEach, describe, expect, it } from "vitest";
import {
  lanArtUrl,
  lanArtUrls,
  lanCacheUrl,
  setConfiguredCacheBase,
  setLanCacheHost,
  setRelayCacheBase,
} from "./lanCache";

afterEach(() => {
  setRelayCacheBase(null);
  setConfiguredCacheBase(null);
  setLanCacheHost(null);
});

describe("deployed card art cache", () => {
  it("keeps card records off the deployed image mirror", () => {
    setConfiguredCacheBase("https://cn-nb2.rains3.com/mymtg/");
    expect(lanArtUrl("normal/front/a/b/card.jpg")).toBe(
      "https://cn-nb2.rains3.com/mymtg/scryfall-img/normal/front/a/b/card.jpg",
    );
    expect(lanCacheUrl("/scryfall-names")).toBeNull();
  });

  it("orders the deployed mirror before relay without moving card records", () => {
    setConfiguredCacheBase("https://static.example/mymtg");
    setRelayCacheBase("https://relay.example/card-cache");
    expect(lanArtUrls("normal/a.jpg")).toEqual([
      "https://static.example/mymtg/scryfall-img/normal/a.jpg",
      "https://relay.example/card-cache/scryfall-img/normal/a.jpg",
    ]);
    expect(lanArtUrl("normal/a.jpg")).toBe(
      "https://static.example/mymtg/scryfall-img/normal/a.jpg",
    );
    expect(lanCacheUrl("/scryfall-names")).toBe("https://relay.example/card-cache/scryfall-names");

    setRelayCacheBase(null);
    expect(lanArtUrls("normal/a.jpg")).toEqual([
      "https://static.example/mymtg/scryfall-img/normal/a.jpg",
    ]);
    expect(lanCacheUrl("/scryfall-names")).toBeNull();
  });

  it("keeps relay-first behavior without a deployed mirror", () => {
    expect(lanArtUrl("normal/a.jpg")).toBeNull();
    expect(lanCacheUrl("/scryfall-names")).toBeNull();

    setRelayCacheBase("https://relay.example/card-cache");
    expect(lanArtUrls("normal/a.jpg")).toEqual([
      "https://relay.example/card-cache/scryfall-img/normal/a.jpg",
    ]);
  });
});

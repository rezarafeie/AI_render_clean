import React from "react";
import { api } from "../api";
import { AuthenticatedMedia } from "../AuthenticatedMedia";
import { faNumber, formatDuration } from "../format";
import type { PreparedAsset } from "./model";
import { MediaStrip } from "./MediaStrip";

/** The files a step prepared, scene by scene: small thumbnails of pictures and clips (a clip plays when clicked) and a slim narration player. */
export default function AssetList({ assets, projectId }: { assets: PreparedAsset[]; projectId: string }) {
  // Pictures that share one group title (the frames built so far, the review frames) are ONE row, side by side like a carousel, not one row each.
  const scenes = [...new Set(assets.map(asset => asset.scene))].sort((a, b) => a - b);
  const keyOf = (scene: number) => { const group = assets.find(asset => asset.scene === scene)?.group; return group && assets.filter(asset => asset.group === group).map(asset => asset.scene).some(other => other !== scene) ? `g:${group}` : `s:${scene}`; };
  const rows = [...new Set(scenes.map(keyOf))];
  return <section className="act-io act-assets"><h5>فایل‌های آماده</h5>
    {rows.map(key => {
      const mine = assets.filter(asset => keyOf(asset.scene) === key).sort((a, b) => a.scene - b.scene);
      const scene = mine[0]?.scene ?? 0;
      const visuals = mine.filter(asset => asset.kind !== "audio");
      const voices = mine.filter(asset => asset.kind === "audio");
      return <div key={scene} className="act-asset-row">
        <b>{mine[0]?.group || `صحنهٔ ${faNumber(scene)}`}</b>
        <MediaStrip label={mine[0]?.group || `صحنهٔ ${faNumber(scene)}`} items={visuals.map(asset => ({ src: api.studioJobFileUrl(projectId, asset.src), kind: asset.kind === "image" ? "image" as const : "video" as const,
          label: asset.label + (typeof asset.duration_s === "number" ? ` · ${formatDuration(asset.duration_s * 1000, true)}` : "") }))}/>
        {voices.map(asset => <div key={asset.src} className="act-voice">
          <AuthenticatedMedia as="audio" controls preload="none" src={api.studioJobFileUrl(projectId, asset.src)}/>
          {asset.text ? <small dir="auto">{asset.text}</small> : null}
        </div>)}
      </div>;
    })}
  </section>;
}

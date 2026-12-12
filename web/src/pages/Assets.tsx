import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, FileCheck2, FolderOpen } from "lucide-react";
import { api, downloadAsset, type Asset, type Page } from "../api";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";
export default function Assets() {
  const [page, setPage] = useState(0);
  const [error, setError] = useState<unknown>();
  const list = useQuery({
    queryKey: ["assets", page],
    queryFn: () => api<Page<Asset>>(`/assets?offset=${page * 24}`),
    refetchInterval: 5000,
  });
  return (
    <>
      <PageHeading
        eyebrow="MEDIA ASSET LIBRARY"
        title="Every asset. A traceable original."
        description="Immutable media, provider-independent keys, and verified SHA-256 checksums."
      />
      <ErrorNotice error={list.error || error} />
      <div className="panel table-wrap">
        <table>
          <thead>
            <tr>
              <th>Asset</th>
              <th>Provenance</th>
              <th>Size</th>
              <th>Integrity</th>
              <th>Download</th>
            </tr>
          </thead>
          <tbody>
            {list.data?.items.map((asset) => (
              <tr key={asset.id}>
                <td>
                  <div className="asset-name">
                    <FileCheck2 size={22} />
                    <div>
                      <strong>
                        {asset.source === "user-reference"
                          ? "Character reference"
                          : asset.source === "licensed-audio-import"
                            ? "Original audio"
                            : asset.source === "audio-preview"
                              ? "Audio preview"
                              : asset.source.startsWith("generated-audio:")
                                ? "Generated audio"
                                : (
                                    {
                                      "final-video": "Final video export",
                                      "final-audio": "Mastered audio",
                                      "final-report": "Final quality report",
                                      "editing-proxy": "Editing proxy",
                                      "timeline-review-proxy":
                                        "Timeline review",
                                      "recorded-original": "Original recording",
                                      "external-generated-original":
                                        "Imported generated media",
                                      "storage-verification":
                                        "Storage verification",
                                    } as Record<string, string>
                                  )[asset.source] || "Media asset"}
                      </strong>
                      <small className="mono">{asset.logical_key}</small>
                    </div>
                  </div>
                </td>
                <td>{asset.source}</td>
                <td>{asset.size} B</td>
                <td>
                  <small className="mono" title={asset.checksum}>
                    {asset.checksum.slice(0, 14)}…
                  </small>
                  <span className="health-ok">SHA-256</span>
                </td>
                <td>
                  <Button
                    variant="outline"
                    aria-label={`Download ${asset.id}`}
                    onClick={() => downloadAsset(asset.id).catch(setError)}
                  >
                    <Download size={15} />
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {list.isPending ? (
          <div className="loading" role="status">
            Loading assets…
          </div>
        ) : (
          !list.data?.items.length && (
            <div className="empty">
              <FolderOpen size={34} />
              <h3>A home for every creative asset.</h3>
              <p>
                Run a storage verification from the job monitor to add your
                first asset.
              </p>
            </div>
          )
        )}
      </div>
      <Pagination
        page={page}
        total={list.data?.total ?? 0}
        onChange={setPage}
      />
    </>
  );
}

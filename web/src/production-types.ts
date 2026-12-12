export type Identity = {
  id: string;
  performer_id: string;
  version: number;
  status: string;
  members: {
    member_id: string;
    name: string;
    role: string;
    instruments: string[];
  }[];
  references: {
    id: string;
    member_id: string;
    asset_id: string;
    view: string;
    permission_evidence: string;
  }[];
};
export type MemberLook = {
  member_id: string;
  name: string;
  role: string;
  instruments: string[];
  reference_asset_id: string;
  costume: string;
  hairstyle: string;
  makeup: string;
  position: string;
};
export type Look = {
  id: string;
  production_id: string;
  version: number;
  status: string;
  content: {
    concept: string;
    identity_version_id: string;
    environment: string;
    lighting: string;
    palette: string[];
    camera: string;
    members: MemberLook[];
    instructions: { layers: { source: string; text: string }[] };
    budget: { status: string };
    limitations: string[];
    approvals: Record<string, boolean>;
  };
};
export type Production = {
  id: string;
  title: string;
  performer_id: string | null;
  identity_version_id: string | null;
  song_id?: string | null;
  format_key: string;
  creative_mode: string;
  instructions: string;
  performer_name?: string;
};
export type Format = {
  key: string;
  name: string;
  environment: string;
  costume: string;
  camera: string;
  required_inputs: string[];
  quality_gates: string[];
};


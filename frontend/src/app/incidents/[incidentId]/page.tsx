import IncidentDetail from "@/components/incident-detail";

type PageProps = {
  params: Promise<{ incidentId: string }>;
};

export default async function IncidentPage({ params }: PageProps) {
  const { incidentId } = await params;
  return <IncidentDetail incidentId={incidentId} />;
}
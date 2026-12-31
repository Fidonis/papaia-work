// The person's projects: chats of one topic with instructions and files that apply to every one
// of them. Nobody else sees them.

import { Link } from "react-router";

import { useProjects } from "../../api/queries";
import { Notice } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { TableScroll } from "../../frame/lists";
import { EmptyState, ErrorMessage, Skeleton } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf } from "../../lib/errors";

export function ProjectsPage() {
  const { t } = useI18n();
  const projects = useProjects();
  const items = projects.data?.items ?? [];
  const limit = projects.data?.limit ?? 0;
  const full = Boolean(projects.data) && items.length >= limit;

  return (
    <section className="page">
      <div className="page-inner">
        <p className="pk-lead">{t("projects.lead")}</p>
        {full ? <Notice tone="info">{t("projects.full", { limit: String(limit) })}</Notice> : null}
        {projects.data && !full ? (
          <div className="pk-cluster preset-actions">
            <Link to="/projects/new" className="pk-btn" data-pk-variant="primary">
              <Icon name="plus" />
              {t("projects.new")}
            </Link>
          </div>
        ) : null}
        {projects.isPending ? (
          <Skeleton lines={3} />
        ) : projects.isError ? (
          <ErrorMessage failure={failureOf(projects.error)} onRetry={() => void projects.refetch()} />
        ) : items.length ? (
          <TableScroll label={t("projects.table")}>
            <table className="pk-table">
              <thead>
                <tr>
                  <th scope="col">{t("projects.col.name")}</th>
                  <th scope="col">{t("projects.col.chats")}</th>
                  <th scope="col">{t("projects.col.files")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((project) => (
                  <tr key={project.id}>
                    <th scope="row">
                      <Link className="pk-link" to={`/projects/${project.id}`}>
                        {project.name}
                      </Link>
                    </th>
                    <td>{project.chats}</td>
                    <td>{project.files}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        ) : (
          <EmptyState icon="folder">{t("projects.empty")}</EmptyState>
        )}
      </div>
    </section>
  );
}

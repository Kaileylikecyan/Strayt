import { useCallback, useEffect, useMemo, useState } from "react";
import { Button, Card, DatePicker, Empty, Form, Input, Modal, Popconfirm, Radio, Select } from "antd";
import { PlusOutlined, UndoOutlined } from "@ant-design/icons";
import dayjs, { type Dayjs } from "dayjs";
import type { ModelProfileOut, ProjectOut } from "@strayt/api-client";
import { ProjectTypeTag } from "@strayt/ui";
import { useApp } from "../store";
import type { SyncSnapshot } from "@strayt/sync-engine";

function pieceStats(snapshot: SyncSnapshot | null, projectId: string) {
  const pieces = (snapshot?.pieces ?? []).filter((p) => p.project_id === projectId);
  const recited = pieces.filter((p) => p.recited).length;
  const lastPosTotal = pieces.reduce((acc, p) => acc + p.last_pos, 0);
  const studied = pieces.filter((p) => p.recited || p.last_pos > 0);
  const lastStudyAt = studied.reduce<string | null>(
    (acc, p) => (acc === null || p.updated_at > acc ? p.updated_at : acc),
    null,
  );
  return { total: pieces.length, recited, avgPos: pieces.length ? Math.round(lastPosTotal / pieces.length) : 0, lastStudyAt };
}

function relTime(iso: string | null): string {
  if (!iso) return "还没开始";
  const t = dayjs(iso);
  const mins = dayjs().diff(t, "minute");
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = dayjs().diff(t, "hour");
  if (hours < 24) return `${hours} 小时前`;
  const days = dayjs().diff(t, "day");
  if (days < 30) return `${days} 天前`;
  return t.format("YYYY-MM-DD");
}

type ModalKind = "create" | "rename" | "profile" | "goal";

/** 项目绑定的模型档案 id（存在 ``api_profile_json.model_profile_id``）。 */
function profileIdOf(p: ProjectOut): string | null {
  const raw = p.api_profile_json as { model_profile_id?: string } | null;
  return raw?.model_profile_id ?? null;
}

export function Projects({
  onOpenRecite,
  onOpenGraph,
}: {
  onOpenRecite: (projectId: string) => void;
  onOpenGraph: (projectId: string) => void;
}) {
  const { snapshot, domain, refresh, lastError, clearError } = useApp();
  const [modalOpen, setModalOpen] = useState(false);
  const [modalType, setModalType] = useState<ModalKind>("create");
  const [targetId, setTargetId] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<ModelProfileOut[]>([]);
  const [form] = Form.useForm<{
    name: string;
    type: "recite" | "graph";
    api_profile_id?: string | null;
    exam_date?: Dayjs | null;
  }>();
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [trash, setTrash] = useState<ProjectOut[]>([]);

  const projects = useMemo(() => [...(snapshot?.projects ?? [])], [snapshot]);

  /** 项目考试目标日（Bootstrap 的 goals 是通用字典，取 exam_date）。 */
  const goalOf = (projectId: string): string | null => {
    const g = (snapshot?.goals ?? []).find((x) => x.project_id === projectId);
    return typeof g?.exam_date === "string" ? g.exam_date : null;
  };

  const loadTrash = useCallback(async () => {
    if (!domain) return;
    try {
      setTrash(await domain.listProjects(true));
    } catch {
      setTrash([]);
    }
  }, [domain]);

  useEffect(() => {
    void loadTrash();
  }, [loadTrash]);

  useEffect(() => {
    if (!domain) return;
    void domain
      .listProfiles()
      .then(setProfiles)
      .catch(() => setProfiles([]));
  }, [domain]);

  if (!domain) return null;

  const openModal = (type: ModalKind, id?: string) => {
    setModalType(type);
    setTargetId(id ?? null);
    setFormError(null);
    form.resetFields();
    if (type === "rename" && id) {
      const p = snapshot?.projects.find((x) => x.id === id);
      form.setFieldsValue({ name: p?.name ?? "" });
    } else if (type === "profile" && id) {
      const p = snapshot?.projects.find((x) => x.id === id);
      form.setFieldsValue({ api_profile_id: p ? profileIdOf(p) : null });
    } else if (type === "goal" && id) {
      const exam = goalOf(id);
      form.setFieldsValue({ exam_date: exam ? dayjs(exam) : null });
    } else {
      form.setFieldsValue({
        name: "",
        type: "recite",
        api_profile_id: profiles.length === 1 ? profiles[0].id : null,
      });
    }
    setModalOpen(true);
  };

  const submit = async (values: {
    name: string;
    type?: "recite" | "graph";
    api_profile_id?: string | null;
    exam_date?: Dayjs | null;
  }) => {
    setBusy(true);
    clearError();
    try {
      if (modalType === "create") {
        await domain.createProject({
          name: values.name,
          type: values.type ?? "recite",
          api_profile_id: values.api_profile_id ?? null,
        });
      } else if (modalType === "rename" && targetId) {
        await domain.renameProject(targetId, values.name);
      } else if (modalType === "profile" && targetId) {
        await domain.setProjectProfile(targetId, values.api_profile_id ?? null);
      } else if (modalType === "goal" && targetId) {
        if (!values.exam_date) throw new Error("请选择考试日期");
        await domain.putGoal(targetId, values.exam_date.format("YYYY-MM-DD"));
      }
      setModalOpen(false);
      await refresh();
    } catch (err) {
      // 重名等业务错误要落在表单上，挂页面顶部用户看不到
      const msg = err instanceof Error ? err.message : String(err);
      setFormError(msg);
      if (modalType === "create" || modalType === "rename") {
        form.setFields([{ name: "name", errors: [msg] }]);
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    try {
      await domain.deleteProject(id);
      await Promise.all([refresh(), loadTrash()]);
    } catch (err) {
      void err;
    }
  };

  const restore = async (id: string) => {
    try {
      await domain.restoreProject(id);
      await Promise.all([refresh(), loadTrash()]);
    } catch (err) {
      void err;
    }
  };

  const empty = projects.length === 0;

  const profileNameOf = (p: ProjectOut): string | null => {
    const id = profileIdOf(p);
    if (!id) return null;
    const found = profiles.find((x) => x.id === id);
    return found ? found.name : "档案已删除，请重新绑定";
  };

  return (
    <div>
      <div className="strayt-row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>项目列表</h3>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => openModal("create")}>
          新建项目
        </Button>
      </div>
      {lastError ? <p className="strayt-muted">{lastError}</p> : null}

      {empty ? (
        <Card style={{ marginTop: "var(--tok-spaceMd-px)" }}>
          还没有项目。点右上角「新建项目」，命名后选择类型，然后到桌面端上传资料加工。
        </Card>
      ) : (
        projects.map((p) => {
          const stats = pieceStats(snapshot, p.id);
          return (
            <Card
              key={p.id}
              size="small"
              style={{ marginTop: "var(--tok-spaceMd-px)" }}
              title={
                <span className="strayt-row">
                  {p.name}
                  <ProjectTypeTag type={p.type} />
                </span>
              }
              extra={
                <span className="strayt-row">
                  <Button size="small" onClick={() => openModal("goal", p.id)}>
                    考试目标
                  </Button>
                  <Button size="small" onClick={() => openModal("profile", p.id)}>
                    模型档案
                  </Button>
                  <Button size="small" onClick={() => openModal("rename", p.id)}>
                    改名
                  </Button>
                  <Popconfirm
                    title="删除项目？"
                    description="将移入服务端回收站，资料与进度不会立即丢失。"
                    onConfirm={() => void remove(p.id)}
                  >
                    <Button size="small" danger>
                      删除
                    </Button>
                  </Popconfirm>
                </span>
              }
            >
              <p className="strayt-muted" style={{ marginTop: 0 }}>
                {dayjs(p.created_at).format("YYYY-MM-DD")} 创建
                {p.type === "recite" ? ` · 篇目 ${stats.total} · 已背 ${stats.recited}` : ""}
                {` · 最近学习 ${relTime(stats.lastStudyAt)}`}
              </p>
              <p className="strayt-muted" style={{ marginTop: 0 }}>
                模型档案：{profileNameOf(p) ?? "未绑定（图谱加工前需绑定）"}
              </p>
              <p className="strayt-muted" style={{ marginTop: 0 }}>
                {(() => {
                  const exam = goalOf(p.id);
                  if (!exam) return "考试目标：未设定";
                  const left = dayjs(exam).startOf("day").diff(dayjs().startOf("day"), "day");
                  const tail = left > 0 ? `剩 ${left} 天` : left === 0 ? "就是今天" : `已过 ${-left} 天`;
                  return `考试目标：${exam}（${tail}）`;
                })()}
              </p>
              {p.type === "recite" ? (
                <Button type="primary" size="small" onClick={() => onOpenRecite(p.id)}>
                  进入背诵舱
                </Button>
              ) : (
                <Button type="primary" size="small" onClick={() => onOpenGraph(p.id)}>
                  进入知识图谱
                </Button>
              )}
            </Card>
          );
        })
      )}

      <Card
        size="small"
        title={`回收站（${trash.length}）`}
        style={{ marginTop: "var(--tok-spaceMd-px)" }}
      >
        {trash.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="回收站是空的" />
        ) : (
          trash.map((p) => (
            <div
              key={p.id}
              className="strayt-row"
              style={{ justifyContent: "space-between", width: "100%" }}
            >
              <span className="strayt-row">
                {p.name}
                <ProjectTypeTag type={p.type} />
                <span className="strayt-muted">
                  删于 {p.deleted_at ? dayjs(p.deleted_at).format("YYYY-MM-DD HH:mm") : "未知"}
                </span>
              </span>
              <Button size="small" icon={<UndoOutlined />} onClick={() => void restore(p.id)}>
                恢复
              </Button>
            </div>
          ))
        )}
      </Card>

      <Modal
        open={modalOpen}
        title={
          modalType === "create"
            ? "新建项目"
            : modalType === "rename"
              ? "重命名"
              : modalType === "goal"
                ? "考试目标"
                : "绑定模型档案"
        }
        onCancel={() => setModalOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={busy}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" onFinish={(v) => void submit(v)}>
          {modalType === "create" || modalType === "rename" ? (
            <Form.Item label="名称" name="name" rules={[{ required: true, message: "请输入名称" }]}>
              <Input maxLength={120} placeholder="如：导游证考试 · 上海导游词" />
            </Form.Item>
          ) : null}
          {modalType === "goal" ? (
            <Form.Item
              label="考试日期"
              name="exam_date"
              rules={[{ required: true, message: "请选择考试日期" }]}
              extra="项目卡片会显示倒计时；阶段计划的到期日仍按每条单独设置。"
            >
              <DatePicker style={{ width: "100%" }} placeholder="选择考试日期" />
            </Form.Item>
          ) : null}
          {modalType === "create" ? (
            <Form.Item label="类型" name="type">
              <Radio.Group optionType="button" buttonStyle="solid">
                <Radio value="recite">背诵型</Radio>
                <Radio value="graph">图谱型</Radio>
              </Radio.Group>
            </Form.Item>
          ) : null}
          {modalType === "create" || modalType === "profile" ? (
            <Form.Item
              label="模型档案"
              name="api_profile_id"
              extra={
                profiles.length === 0
                  ? "还没有模型档案，请先到「设置 → 模型档案」新建（选 Key + 模型）。"
                  : "图谱抽取按项目取这个档案；留空 = 解绑。"
              }
            >
              <Select
                allowClear
                placeholder={profiles.length === 0 ? "暂无模型档案" : "选择模型档案"}
                options={profiles.map((x) => ({ value: x.id, label: x.name }))}
                notFoundContent="暂无模型档案"
              />
            </Form.Item>
          ) : null}
          {modalType === "create" ? (
            <p className="strayt-muted">
              背诵型 = 中英对齐 + 背诵舱；图谱型 = 概念图谱（加工需绑定模型档案）。类型创建后不可改。
            </p>
          ) : null}
          {formError ? <p style={{ color: "var(--tok-colorError)", margin: 0 }}>{formError}</p> : null}
        </Form>
      </Modal>
    </div>
  );
}
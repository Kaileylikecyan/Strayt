import { useEffect, useMemo, useState } from "react";
import { Button, Card, Checkbox, DatePicker, Empty, Form, Input, Modal, Popconfirm, Select, Tag } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { HeatCell } from "@strayt/ui";
import { useApp } from "../store";

const DEFAULT_ITEMS = ["学习打卡"];

function parseItems(raw: string | null): string[] {
  if (!raw) return DEFAULT_ITEMS;
  try {
    const v = JSON.parse(raw);
    if (Array.isArray(v)) return v.map(String);
  } catch (err) {
    void err;
  }
  return [raw];
}

export function CheckinPage() {
  const { api, domain, snapshot, save, refresh } = useApp();
  const [items, setItems] = useState(DEFAULT_ITEMS);
  const [selected, setSelected] = useState<string[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [planOpen, setPlanOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [planBusy, setPlanBusy] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [filterProject, setFilterProject] = useState<string | undefined>(undefined);
  const [form] = Form.useForm<{
    project_id: string;
    title: string;
    due_date: Dayjs | null;
  }>();

  const today = dayjs().format("YYYY-MM-DD");

  useEffect(() => {
    let alive = true;
    void api?.domain
      .getKv("checkin_items")
      .then((kv) => {
        if (alive) setItems(parseItems(kv.value ?? null));
      })
      .catch(() => void 0);
    return () => {
      alive = false;
    };
  }, [api]);

  const todayEntry = snapshot?.checkins.find((c) => c.date === today);
  const effective = selected ?? todayEntry?.items_json ?? [];

  const heat = useMemo(() => {
    const map = new Map<string, number>();
    for (const c of snapshot?.checkins ?? []) map.set(c.date, c.items_json.length);
    const cells: Array<{ date: string; level: 0 | 1 | 2 | 3 | 4 }> = [];
    for (let i = 29; i >= 0; i--) {
      const d = dayjs().subtract(i, "day").format("YYYY-MM-DD");
      const raw = map.get(d) ?? 0;
      cells.push({ date: d, level: (Math.min(raw, 4) as 0 | 1 | 2 | 3 | 4) });
    }
    return cells;
  }, [snapshot]);

  const streak = useMemo(() => {
    const dates = new Set((snapshot?.checkins ?? []).map((c) => c.date));
    let n = 0;
    for (let i = 0; ; i++) {
      if (dates.has(dayjs().subtract(i, "day").format("YYYY-MM-DD"))) n += 1;
      else break;
    }
    return n;
  }, [snapshot]);

  const todayTodos = useMemo(
    () => (snapshot?.plans ?? []).filter((p) => p.due_date === today && p.status !== "done"),
    [snapshot, today],
  );

  const projects = useMemo(() => snapshot?.projects ?? [], [snapshot]);
  const projectName = (id: string) => projects.find((p) => p.id === id)?.name ?? "未知项目";

  const visiblePlans = useMemo(() => {
    const rows = (snapshot?.plans ?? []).filter(
      (p) => !filterProject || p.project_id === filterProject,
    );
    return [...rows].sort((a, b) => {
      if ((a.status === "done") !== (b.status === "done")) return a.status === "done" ? 1 : -1;
      return (a.due_date ?? "9999-12-31").localeCompare(b.due_date ?? "9999-12-31");
    });
  }, [snapshot, filterProject]);

  const openCreate = () => {
    setEditingId(null);
    setPlanError(null);
    form.resetFields();
    form.setFieldsValue({
      project_id: filterProject ?? projects[0]?.id ?? "",
      title: "",
      due_date: null,
    });
    setPlanOpen(true);
  };

  const openEdit = (plan: (typeof visiblePlans)[number]) => {
    setEditingId(plan.id);
    setPlanError(null);
    form.resetFields();
    form.setFieldsValue({
      project_id: plan.project_id,
      title: plan.title,
      due_date: plan.due_date ? dayjs(plan.due_date) : null,
    });
    setPlanOpen(true);
  };

  const submitPlan = async (values: {
    project_id: string;
    title: string;
    due_date: Dayjs | null;
  }) => {
    if (!domain) return;
    setPlanBusy(true);
    setPlanError(null);
    const due = values.due_date ? values.due_date.format("YYYY-MM-DD") : null;
    try {
      if (editingId) {
        await domain.updatePlan(editingId, { title: values.title, due_date: due });
      } else {
        await domain.createPlan({
          project_id: values.project_id,
          title: values.title,
          due_date: due,
        });
      }
      setPlanOpen(false);
      await refresh();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setPlanError(msg);
      if (!editingId) form.setFields([{ name: "title", errors: [msg] }]);
    } finally {
      setPlanBusy(false);
    }
  };

  const removePlan = async (planId: string) => {
    if (!domain) return;
    try {
      await domain.deletePlan(planId);
      await refresh();
    } catch (err) {
      void err;
    }
  };

  const saveCheckin = async () => {
    setSaving(true);
    try {
      const res = await save({ entity: "checkin", entity_id: today, patch: { items_json: effective } });
      if (res === "queued" || res === "direct") {
        setSelected(null);
        void refresh();
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <div className="strayt-row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>今日打卡</h3>
        <span className="strayt-muted">连续 {streak} 天</span>
      </div>

      <Card size="small" style={{ marginTop: "var(--tok-spaceMd-px)" }}>
        <Checkbox.Group
          value={effective}
          onChange={(vals) => setSelected(vals as string[])}
          options={items.map((it) => ({ label: it, value: it }))}
          style={{ width: "100%" }}
        />
        <Button
          type="primary"
          block
          loading={saving}
          style={{ marginTop: "var(--tok-spaceMd-px)" }}
          onClick={() => void saveCheckin()}
        >
          保存今日打卡
        </Button>
        <p className="strayt-muted" style={{ marginBottom: 0 }}>
          离线时先入队，联网自动补传。
        </p>
      </Card>

      <Card size="small" title="近 30 天" style={{ marginTop: "var(--tok-spaceMd-px)" }}>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(10, var(--tok-spaceMd-px))",
            gap: "var(--tok-spaceXs-px)",
          }}
        >
          {heat.map((cell) => (
            <HeatCell key={cell.date} level={cell.level} />
          ))}
        </div>
      </Card>

      <Card size="small" title="今天待办" style={{ marginTop: "var(--tok-spaceMd-px)" }}>
        {todayTodos.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="今天没有待办计划" />
        ) : (
          todayTodos.map((t) => (
            <div key={t.id} className="strayt-row" style={{ justifyContent: "space-between", width: "100%" }}>
              <span>{t.title}</span>
              <Button
                size="small"
                type="primary"
                onClick={() =>
                  void save({ entity: "plan", entity_id: t.id, patch: { status: "done" } }).then(() =>
                    void refresh(),
                  )
                }
              >
                完成
              </Button>
            </div>
          ))
        )}
      </Card>

      <Card
        size="small"
        title="阶段计划"
        style={{ marginTop: "var(--tok-spaceMd-px)" }}
        extra={
          <span className="strayt-row">
            <Select
              size="small"
              allowClear
              placeholder="全部项目"
              style={{ minWidth: "calc(var(--tok-spaceLg-px) * 6)" }}
              value={filterProject}
              options={projects.map((p) => ({ value: p.id, label: p.name }))}
              onChange={(v) => setFilterProject(v)}
            />
            <Button size="small" type="primary" disabled={projects.length === 0} onClick={openCreate}>
              新建计划
            </Button>
          </span>
        }
      >
        {projects.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="先建一个项目，再制定阶段计划" />
        ) : visiblePlans.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有阶段计划" />
        ) : (
          visiblePlans.map((p) => (
            <div
              key={p.id}
              className="strayt-row"
              style={{ justifyContent: "space-between", width: "100%" }}
            >
              <span className="strayt-row">
                <span>{p.title}</span>
                <span className="strayt-muted">{projectName(p.project_id)}</span>
                <span className="strayt-muted">
                  {p.due_date ? `${p.due_date} 到期` : "未排期"}
                </span>
                {p.status === "done" ? (
                  <Tag color="var(--tok-colorSuccess)">已完成</Tag>
                ) : p.status === "doing" ? (
                  <Tag color="var(--tok-colorPrimary)">进行中</Tag>
                ) : (
                  <Tag>待办</Tag>
                )}
              </span>
              <span className="strayt-row">
                <Button size="small" onClick={() => openEdit(p)}>
                  编辑
                </Button>
                <Popconfirm
                  title="删除这条计划？"
                  onConfirm={() => void removePlan(p.id)}
                >
                  <Button size="small" danger>
                    删除
                  </Button>
                </Popconfirm>
              </span>
            </div>
          ))
        )}
      </Card>

      <Modal
        open={planOpen}
        title={editingId ? "编辑阶段计划" : "新建阶段计划"}
        onCancel={() => setPlanOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={planBusy}
        okText="保存"
        destroyOnHidden
      >
        <Form form={form} layout="vertical" onFinish={(v) => void submitPlan(v)}>
          <Form.Item label="项目" name="project_id" rules={[{ required: true, message: "请选择项目" }]}>
            <Select
              disabled={editingId !== null}
              options={projects.map((p) => ({ value: p.id, label: p.name }))}
              placeholder="选择项目"
            />
          </Form.Item>
          <Form.Item
            label="计划内容"
            name="title"
            rules={[{ required: true, message: "请输入计划内容" }]}
          >
            <Input maxLength={255} placeholder="如：精读第 3 章 / 背完 20 个知识节点" />
          </Form.Item>
          <Form.Item label="到期日" name="due_date" extra="留空 = 未排期；逾期条目会在「今天待办」里标红。">
            <DatePicker style={{ width: "100%" }} placeholder="选择到期日" />
          </Form.Item>
          {planError ? (
            <p style={{ color: "var(--tok-colorError)", margin: 0 }}>{planError}</p>
          ) : null}
        </Form>
      </Modal>
    </div>
  );
}
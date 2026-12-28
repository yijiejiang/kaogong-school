import SwiftUI

struct SkillMapView: View {
    @State private var data: SkillMapResponse?
    @State private var loading = true
    @State private var error: String?
    @State private var selectedSubject = ""
    @State private var focus = "all"
    @State private var origin = "all"
    @State private var collapsed: Set<String> = []
    @State private var selectedSkill: SkillMapSkill?

    private var groups: [SkillMapModule] {
        (data?.subjects ?? [])
            .filter { selectedSubject.isEmpty || $0.subject == selectedSubject }
            .compactMap { group in
                let visible = group.skills.filter { skill in
                    switch focus {
                    case "weak":
                        return skill.masteryStatus == "learning"
                            || skill.masteryStatus == "unpracticed"
                    case "due":
                        return skill.masteryStatus == "due"
                    default:
                        return true
                    }
                }
                guard !visible.isEmpty else { return nil }
                return SkillMapModule(
                    subject: group.subject,
                    module: group.module,
                    counts: group.counts,
                    health: group.health,
                    total: group.total,
                    needsWork: group.needsWork,
                    weakRatio: group.weakRatio,
                    averageScore: group.averageScore,
                    skills: visible
                )
            }
    }

    private var subjects: [String] {
        Array(Set((data?.subjects ?? []).map(\.subject))).sorted()
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let data {
                    summary(data)
                    Picker("科目", selection: $selectedSubject) {
                        Text("全部").tag("")
                        ForEach(subjects, id: \.self) { subject in
                            Text(subject).tag(subject)
                        }
                    }
                    .pickerStyle(.segmented)
    
                    Picker("筛选", selection: $focus) {
                        Text("全部").tag("all")
                        Text("只看薄弱").tag("weak")
                        Text("只看待复习").tag("due")
                    }
                    .pickerStyle(.segmented)

                    Picker("来源", selection: $origin) {
                        Text("全部").tag("all")
                        Text("自建").tag("manual")
                        Text("抽取").tag("extracted")
                        Text("导入包").tag("imported")
                    }
                    .pickerStyle(.segmented)
                    .onChange(of: origin) { _, _ in
                        Task { await load() }
                    }

                    Text("自建：手动新增；抽取：从导入资料自动抽取，显示来源资料名；导入包：从「技能来源」安装的技能包，显示来源包名或文件名中的作者。")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)

                    ForEach(groups) { group in
                        moduleCard(group)
                    }
                } else if loading {
                    ProgressView("正在生成技能地图…")
                        .frame(maxWidth: .infinity, minHeight: 240)
                } else {
                    ContentUnavailableView(
                        "暂无技能",
                        systemImage: "target",
                        description: Text(error ?? "先在资料库上传资料，入库后会自动挖掘技能。")
                    )
                }
            }
            .padding()
        }
        .background(Theme.background.ignoresSafeArea())
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                NavigationLink {
                    SkillSourcesView()
                } label: {
                    Image(systemName: "shippingbox")
                }
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .sheet(item: $selectedSkill) { skill in
            SkillMapDetailSheet(
                skill: skill,
                modules: data?.modules ?? []
            ) {
                Task { await load() }
            }
        }
    }

    private struct MasteryStat: Identifiable {
        let label: String
        let count: Int
        let color: Color
        var id: String { label }
    }

    private func stats(_ data: SkillMapResponse) -> [MasteryStat] {
        [
            MasteryStat(label: "熟练", count: data.summary["strong"] ?? 0, color: .green),
            MasteryStat(label: "会用", count: data.summary["practicing"] ?? 0, color: .blue),
            MasteryStat(label: "了解", count: data.summary["learning"] ?? 0, color: .orange),
            MasteryStat(label: "不清楚", count: data.summary["unpracticed"] ?? 0, color: Theme.muted),
            MasteryStat(label: "待复习", count: data.summary["due"] ?? 0, color: .red),
        ]
    }

    private func summary(_ data: SkillMapResponse) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if let headline = data.headline, !headline.isEmpty {
                Text(headline)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(Theme.ink)
            }
            HStack(spacing: 4) {
                ForEach(stats(data)) { item in
                    if item.count > 0 {
                        RoundedRectangle(cornerRadius: 2)
                            .fill(item.color)
                            .frame(height: 8)
                            .frame(maxWidth: .infinity)
                            .opacity(0.85)
                    }
                }
            }
            .background(Theme.line.opacity(0.4))
            .clipShape(Capsule())
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                ForEach(stats(data)) { item in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(item.label).font(.caption2).foregroundStyle(Theme.muted)
                        Text("\(item.count)").font(.title3.bold()).foregroundStyle(item.color)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10)
                    .background(Theme.paper)
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.line))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                }
            }
        }
    }

    private func moduleCard(_ group: SkillMapModule) -> some View {
        let key = group.id
        let isCollapsed = collapsed.contains(key)
        let total = group.total ?? group.skills.count
        let health = group.health ?? 0
        let needsWork = group.needsWork ?? 0
        return VStack(alignment: .leading, spacing: 8) {
            Button {
                if isCollapsed {
                    collapsed.remove(key)
                } else {
                    collapsed.insert(key)
                }
            } label: {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text("\(group.subject) · \(group.module)")
                            .font(.headline)
                            .foregroundStyle(Theme.ink)
                        Text("\(total) 项")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                        if needsWork > 0 {
                            Text("待补 \(needsWork)")
                                .font(.caption2)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(Color.orange.opacity(0.15))
                                .foregroundStyle(.orange)
                                .clipShape(Capsule())
                        }
                        Spacer()
                        Image(systemName: isCollapsed ? "chevron.right" : "chevron.down")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                    HStack(spacing: 6) {
                        GeometryReader { proxy in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Theme.line.opacity(0.5))
                                Capsule()
                                    .fill(healthColor(health))
                                    .frame(width: max(4, proxy.size.width * health / 100))
                            }
                        }
                        .frame(height: 6)
                        Text("\(Int(health))")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                            .frame(width: 26, alignment: .trailing)
                    }
                }
            }
            .buttonStyle(.plain)

            if !isCollapsed {
                LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible()), GridItem(.flexible())], spacing: 6) {
                    ForEach(group.skills) { skill in
                        Button {
                            selectedSkill = skill
                        } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(skill.name)
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(Theme.ink)
                                    .lineLimit(2)
                                    .multilineTextAlignment(.leading)
                                    .padding(.trailing, 64)
                                HStack(spacing: 3) {
                                    Text(skill.masteryLabel)
                                        .font(.system(size: 9))
                                        .foregroundStyle(masteryColor(skill.masteryStatus))
                                    Spacer(minLength: 0)
                                    if let score = skill.score {
                                        Text("\(Int(score))")
                                            .font(.system(size: 9))
                                            .foregroundStyle(masteryColor(skill.masteryStatus))
                                    }
                                }
                            }
                            .frame(maxWidth: .infinity, minHeight: 52, alignment: .topLeading)
                            .padding(7)
                            .background(masteryColor(skill.masteryStatus).opacity(0.10))
                            .overlay(
                                RoundedRectangle(cornerRadius: 8)
                                    .stroke(masteryColor(skill.masteryStatus).opacity(0.32))
                            )
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                            .overlay(alignment: .topTrailing) {
                                Text(skill.sourceBadgeLabel)
                                .font(.system(size: 7, weight: .semibold))
                                .lineLimit(1)
                                .minimumScaleFactor(0.7)
                                .frame(maxWidth: 60, alignment: .trailing)
                                .foregroundStyle(skill.sourceBadgeColor)
                                .padding(.horizontal, 3)
                                .padding(.vertical, 1)
                                .background(skill.sourceBadgeColor.opacity(0.12))
                                .clipShape(Capsule())
                                .padding(4)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
        .padding(14)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func healthColor(_ health: Double) -> Color {
        if health >= 70 { return .green }
        if health >= 45 { return .blue }
        if health >= 25 { return .orange }
        return .red
    }

    private func masteryColor(_ status: String) -> Color {
        switch status {
        case "strong": return .green
        case "practicing": return .blue
        case "learning": return .orange
        case "due": return .red
        default: return Theme.muted
        }
    }

    private func load() async {
        loading = true
        defer { loading = false }
        do {
            data = try await APIClient.shared.skillMap(
                origin: origin == "all" ? nil : origin
            )
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct SkillMapDetailSheet: View {
    let skill: SkillMapSkill
    let modules: [SkillMapModuleOption]
    let onChanged: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var detail: SkillDetailResponse?
    @State private var editing = false
    @State private var name: String
    @State private var summary: String
    @State private var moduleID: String
    @State private var saving = false
    @State private var deleting = false
    @State private var confirmingDelete = false
    @State private var error: String?

    init(
        skill: SkillMapSkill,
        modules: [SkillMapModuleOption],
        onChanged: @escaping () -> Void
    ) {
        self.skill = skill
        self.modules = modules
        self.onChanged = onChanged
        _name = State(initialValue: skill.name)
        _summary = State(initialValue: skill.summary)
        let initialModule = modules.first {
            $0.subject == skill.subject && $0.module == skill.module
        }?.id ?? "\(skill.subject) · \(skill.module)"
        _moduleID = State(initialValue: initialModule)
    }

    private var imported: Bool { skill.origin == "imported" }
    private var extracted: Bool { skill.origin == "extracted" }
    private var sourceBadgeLabel: String { skill.sourceBadgeLabel }
    private var sourceBadgeColor: Color { skill.sourceBadgeColor }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack(spacing: 6) {
                        Text(skill.name).font(.title3.bold())
                        Spacer()
                        Text(sourceBadgeLabel)
                            .font(.caption2.weight(.semibold))
                            .lineLimit(1)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(sourceBadgeColor.opacity(0.12))
                            .foregroundStyle(sourceBadgeColor)
                            .clipShape(Capsule())
                        Text(skill.masteryLabel)
                            .font(.caption2.weight(.medium))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(Theme.accentSoft)
                            .foregroundStyle(Theme.accent)
                            .clipShape(Capsule())
                    }
                    if editing {
                        editor
                    } else if !skill.summary.isEmpty {
                        MathText(content: skill.summary).font(.subheadline)
                    }
                    HStack(spacing: 12) {
                        Text(
                            skill.knowledgePointName.isEmpty
                                ? "未关联知识点"
                                : skill.knowledgePointName
                        )
                        Text("来源 \(sourceBadgeLabel)")
                        Text("练习 \(skill.attempts) 次")
                        if let score = skill.score { Text("掌握 \(Int(score))") }
                    }
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                    if let error {
                        Text(error).font(.caption).foregroundStyle(.red)
                    }
                    if skill.masterySource == "knowledge_point" {
                        Text("当前分数按知识点练习结果估算，完成更多相关题目后会切换为技能级数据。")
                            .font(.caption2)
                            .foregroundStyle(.orange)
                    }
                    section("怎么考", skill.examPatterns)
                    section("题目识别信号", skill.signals)
                    section("标准步骤", skill.steps, ordered: true)
                    section("易错点", skill.pitfalls)
                    section("常见变式", skill.variants)
                    section("出题人怎么设干扰", skill.questionDesign)
                    if !skill.connections.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("关联知识点").font(.caption.bold())
                            ForEach(skill.connections) { item in
                                Text("\(item.relation)：\(item.name)").font(.caption)
                            }
                        }
                    }
                    if let units = detail?.units, !units.isEmpty {
                        VStack(alignment: .leading, spacing: 5) {
                            Text("来源资料").font(.caption.bold())
                            ForEach(units.prefix(5)) { unit in
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(unit.title).font(.caption)
                                    Text(unit.materialTitle)
                                        .font(.caption2)
                                        .foregroundStyle(Theme.muted)
                                }
                                .padding(7)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(Theme.paper)
                                .clipShape(RoundedRectangle(cornerRadius: 7))
                            }
                        }
                    }
                    if !editing {
                        Button(role: .destructive) {
                            confirmingDelete = true
                        } label: {
                            Label("删除技能", systemImage: "trash")
                                .font(.caption)
                        }
                        .padding(.top, 4)
                    }
                }
                .padding()
            }
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("技能详情")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    if !editing {
                        Button("编辑") { editing = true }
                    }
                }
            }
            .alert("删除技能", isPresented: $confirmingDelete) {
                Button("删除", role: .destructive) {
                    Task { await remove() }
                }
                Button("取消", role: .cancel) {}
            } message: {
                Text(
                    imported
                        ? "重新导入该来源后，技能可能再次出现。"
                        : extracted
                            ? "重新抽取该来源资料后，技能可能再次出现。"
                            : "删除后不可恢复。"
                )
            }
            .task {
                detail = try? await APIClient.shared.skillDetail(id: skill.id)
            }
        }
    }

    private var editor: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField("名称", text: $name)
                .textFieldStyle(.roundedBorder)
            TextEditor(text: $summary)
                .frame(minHeight: 90)
                .padding(6)
                .background(Theme.paper)
                .overlay(
                    RoundedRectangle(cornerRadius: 8).stroke(Theme.line)
                )
            Picker("所属板块", selection: $moduleID) {
                ForEach(modules) { option in
                    Text(option.label).tag(option.id)
                }
            }
            .pickerStyle(.menu)
            Text("换板块后，如果原知识点不属于新板块，会自动解除知识点关联；技能内容和练习记录保留。")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            HStack {
                Button {
                    Task { await save() }
                } label: {
                    if saving {
                        ProgressView()
                    } else {
                        Text("保存")
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(
                    saving
                        || name.trimmingCharacters(
                            in: .whitespacesAndNewlines
                        ).isEmpty
                )
                Button("取消") {
                    editing = false
                    error = nil
                }
                .buttonStyle(.bordered)
            }
        }
        .padding(12)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private func save() async {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        guard let option = modules.first(where: { $0.id == moduleID }) else {
            error = "请选择所属板块。"
            return
        }
        saving = true
        error = nil
        do {
            _ = try await APIClient.shared.updateSkill(
                id: skill.id,
                name: trimmed,
                summary: summary,
                subject: option.subject,
                module: option.module
            )
            onChanged()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
        saving = false
    }

    private func remove() async {
        guard !deleting else { return }
        deleting = true
        error = nil
        do {
            try await APIClient.shared.deleteSkill(id: skill.id)
            onChanged()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
        deleting = false
    }

    private func section(_ title: String, _ items: [String], ordered: Bool = false) -> some View {
        let values = items.filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
        return Group {
            if !values.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.caption.bold())
                    ForEach(Array(values.enumerated()), id: \.offset) { index, item in
                        MathText(content: ordered ? "\(index + 1). \(item)" : "• \(item)")
                            .font(.caption)
                    }
                }
            }
        }
    }
}

private extension SkillMapSkill {
    var sourceBadgeLabel: String {
        switch origin ?? "" {
        case "imported": return sourceLabel ?? "导入包"
        case "extracted": return sourceLabel ?? "资料抽取"
        default: return "自建"
        }
    }

    var sourceBadgeColor: Color {
        switch origin ?? "" {
        case "imported": return .blue
        case "extracted": return .orange
        default: return .green
        }
    }
}

import SwiftUI

struct KnowledgeMiningView: View {
    private enum Tab: String, CaseIterable {
        case units = "知识单元"
        case skills = "技能"
    }

    @State private var tab: Tab = .units
    @State private var filter = "draft"
    @State private var units: [KnowledgeUnitItem] = []
    @State private var skills: [SkillItem] = []
    @State private var materials: [MaterialItem] = []
    @State private var loading = true
    @State private var busy = false
    @State private var error: String?
    @State private var notice: String?
    @State private var selectedUnit: KnowledgeUnitItem?
    @State private var selectedSkill: SkillItem?
    @State private var creating = false
    @State private var presentationUnit: KnowledgeUnitItem?
    @State private var presentingId: String?

    private struct MiningFilter: Identifiable {
        let value: String
        let label: String
        var id: String { value }
    }

    private var filters: [MiningFilter] {
        var items = [
            MiningFilter(value: "draft", label: "待审核"),
            MiningFilter(value: "proposal", label: "新知识点"),
            MiningFilter(value: "approved", label: "已通过"),
            MiningFilter(value: "rejected", label: "已驳回"),
        ]
        if tab == .units {
            items.append(MiningFilter(value: "presentation", label: "有演示"))
        }
        items.append(MiningFilter(value: "", label: "全部"))
        return items
    }

    private var visibleUnits: [KnowledgeUnitItem] {
        if filter == "presentation" {
            return units.filter { $0.presentationReady }
        }
        return units
    }

    var body: some View {
        List {
            Section {
                Picker("类型", selection: $tab) {
                    ForEach(Tab.allCases, id: \.self) { item in
                        Text(item.rawValue).tag(item)
                    }
                }
                .pickerStyle(.segmented)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(filters) { item in
                            Button {
                                filter = item.value
                                Task { await load() }
                            } label: {
                                Text(item.label)
                                    .font(.caption.weight(.medium))
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 5)
                                    .background(filter == item.value ? Theme.solid : Theme.paper)
                                    .foregroundStyle(filter == item.value ? Theme.onSolid : Theme.muted)
                                    .clipShape(Capsule())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }
    
            if let error {
                Section {
                    Text(error).font(.caption).foregroundStyle(.red)
                }
            }
    
            if busy {
                Section {
                    HStack(spacing: 8) {
                        ProgressView()
                        Text("正在抽取，可能需要几分钟…").font(.caption)
                    }
                }
            }
    
            if loading {
                ProgressView("加载中…")
            } else if tab == .units {
                if visibleUnits.isEmpty {
                    ContentUnavailableView(
                        filter == "presentation" ? "暂无演示" : "暂无知识笔记",
                        systemImage: "sparkles",
                        description: Text(
                            filter == "presentation"
                                ? "还没有生成演示的知识单元。点知识旁边的「生成演示」即可。"
                                : "在对话里让答疑老师分析一道题，再说「保存到知识挖掘」。"
                        )
                    )
                } else {
                    ForEach(visibleUnits) { unit in
                        HStack(spacing: 8) {
                            Button {
                                selectedUnit = unit
                            } label: {
                                unitRow(unit)
                            }
                            .buttonStyle(.plain)

                            Button {
                                Task { await openPresentation(unit) }
                            } label: {
                                if presentingId == unit.id {
                                    ProgressView()
                                        .controlSize(.small)
                                } else {
                                    Label(
                                        unit.presentationReady ? "演示" : "生成演示",
                                        systemImage: "play.rectangle"
                                    )
                                    .font(.caption.weight(.medium))
                                }
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                            .tint(Theme.accent)
                            .disabled(presentingId != nil)
                        }
                        .swipeActions(edge: .leading) {
                            if unit.status != "approved" {
                                Button("通过") { Task { await setUnit(unit, "approved") } }
                                    .tint(.green)
                            }
                        }
                        .swipeActions(edge: .trailing) {
                            if unit.status != "rejected" {
                                Button("驳回", role: .destructive) {
                                    Task { await setUnit(unit, "rejected") }
                                }
                            }
                        }
                    }
                }
            } else {
                if skills.isEmpty {
                    ContentUnavailableView(
                        "暂无技能",
                        systemImage: "target",
                        description: Text("技能地图已内置花生十三体系，需要新增时在对话里说「把这个技能加到技能地图」。")
                    )
                } else {
                    ForEach(skills) { skill in
                        Button {
                            selectedSkill = skill
                        } label: {
                            skillRow(skill)
                        }
                        .buttonStyle(.plain)
                        .swipeActions(edge: .leading) {
                            if skill.status != "approved" {
                                Button("通过") { Task { await setSkill(skill, "approved") } }
                                    .tint(.green)
                            }
                        }
                        .swipeActions(edge: .trailing) {
                            if skill.status != "rejected" {
                                Button("驳回", role: .destructive) {
                                    Task { await setSkill(skill, "rejected") }
                                }
                            }
                        }
                    }
                }
            }
        }
        .sheet(isPresented: $creating) {
            CreateKnowledgeUnitSheet { title, summary, steps, pitfalls, variants, kp in
                creating = false
                Task {
                    busy = true
                    defer { busy = false }
                    do {
                        _ = try await APIClient.shared.createKnowledgeUnit(
                            title: title,
                            summary: summary,
                            steps: steps,
                            pitfalls: pitfalls,
                            variants: variants,
                            knowledgePointName: kp
                        )
                        notice = "已新增知识条目"
                        await load()
                    } catch {
                        self.error = error.localizedDescription
                    }
                }
            }
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    creating = true
                } label: {
                    Image(systemName: "plus")
                }
                .disabled(busy)
            }
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Text("从整份资料批量抽取")
                        .font(.caption2)
                    if materials.isEmpty {
                        Text("没有可抽取的资料")
                    }
                    ForEach(materials) { material in
                        Button(material.title) {
                            Task { await extract(material) }
                        }
                    }
                } label: {
                    Image(systemName: "arrow.triangle.2.circlepath")
                }
                .disabled(busy)
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .onChange(of: tab) { _, value in
            if value == .skills && filter == "presentation" {
                filter = ""
                Task { await load() }
            }
        }
        .fullScreenCover(item: $presentationUnit) { unit in
            if let url = APIClient.shared.knowledgePresentationURL(id: unit.id) {
                PresentationScreen(url: url)
            } else {
                ContentUnavailableView(
                    "演示地址无效",
                    systemImage: "exclamationmark.triangle",
                    description: Text("请检查后端连接地址。")
                )
            }
        }
        .sheet(item: $selectedUnit) { unit in
            UnitDetailSheet(unit: unit) {
                selectedUnit = nil
                Task { await load() }
            }
        }
        .sheet(item: $selectedSkill) { skill in
            SkillDetailSheet(skill: skill) {
                selectedSkill = nil
                Task { await load() }
            }
        }
        .alert("完成", isPresented: Binding(
            get: { notice != nil },
            set: { if !$0 { notice = nil } }
        )) {
            Button("好", role: .cancel) {}
        } message: {
            Text(notice ?? "")
        }
    }

    private func unitRow(_ unit: KnowledgeUnitItem) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                Text(unit.title)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(Theme.ink)
                    .lineLimit(2)
                Spacer()
                Text(unit.status == "approved" ? "已通过" : unit.status == "rejected" ? "已驳回" : "待审核")
                    .font(.caption2)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(statusColor(unit.status).opacity(0.15))
                    .foregroundStyle(statusColor(unit.status))
                    .clipShape(Capsule())
            }
            if !unit.proposedKnowledgePoint.isEmpty {
                Text("新知识点候选：\(unit.proposedKnowledgePoint)")
                    .font(.caption2)
                    .foregroundStyle(.blue)
            }
            HStack(spacing: 8) {
                if !unit.knowledgePointName.isEmpty {
                    Text(unit.knowledgePointName)
                }
                if !unit.skillName.isEmpty {
                    Text(unit.skillName)
                }
                Text(unit.extractionModel)
            }
            .font(.caption2)
            .foregroundStyle(Theme.muted)
            if !unit.summary.isEmpty {
                MathText(content: unit.summary)
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                    .lineLimit(2)
            }
        }
        .padding(.vertical, 2)
    }

    private func skillRow(_ skill: SkillItem) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(skill.name)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(Theme.ink)
                Spacer()
                Text(skill.status == "approved" ? "已通过" : skill.status == "rejected" ? "已驳回" : "待审核")
                    .font(.caption2)
                    .foregroundStyle(statusColor(skill.status))
            }
            HStack(spacing: 8) {
                if !skill.knowledgePointName.isEmpty {
                    Text(skill.knowledgePointName)
                }
                if !skill.module.isEmpty {
                    Text(skill.module)
                }
                Text("来源 \(skill.sourceUnitIds.count)")
            }
            .font(.caption2)
            .foregroundStyle(Theme.muted)
            if let pattern = skill.examPatterns.first, !pattern.isEmpty {
                Text("怎么考：\(pattern)")
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                    .lineLimit(2)
            }
        }
        .padding(.vertical, 2)
    }

    private func statusColor(_ status: String) -> Color {
        switch status {
        case "approved": return .green
        case "rejected": return .red
        default: return .orange
        }
    }

    private func load() async {
        loading = true
        defer { loading = false }
        do {
            let unitStatus = (filter == "proposal" || filter == "presentation")
                ? nil : filter
            let skillStatus = (filter == "proposal" || filter == "presentation")
                ? nil : filter
            async let unitTask = APIClient.shared.knowledgeUnits(
                status: unitStatus,
                hasProposal: filter == "proposal"
            )
            async let skillTask = APIClient.shared.skills(status: skillStatus)
            async let materialTask = APIClient.shared.materials()
            units = try await unitTask
            skills = try await skillTask
            materials = try await materialTask
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func setUnit(_ unit: KnowledgeUnitItem, _ status: String) async {
        do {
            _ = try await APIClient.shared.updateKnowledgeUnitStatus(
                id: unit.id,
                status: status
            )
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func setSkill(_ skill: SkillItem, _ status: String) async {
        do {
            _ = try await APIClient.shared.updateSkillStatus(
                id: skill.id,
                status: status
            )
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func openPresentation(_ unit: KnowledgeUnitItem) async {
        if unit.presentationReady {
            presentationUnit = unit
            return
        }
        guard presentingId == nil else { return }
        presentingId = unit.id
        defer { presentingId = nil }
        do {
            _ = try await APIClient.shared.generateKnowledgePresentation(id: unit.id)
            await load()
            presentationUnit = units.first(where: { $0.id == unit.id }) ?? unit
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func extract(_ material: MaterialItem) async {
        busy = true
        defer { busy = false }
        do {
            let result = try await APIClient.shared.extractMaterialUnits(
                materialId: material.id
            )
            let presentationPart = (result.presentations ?? 0) > 0
                ? "、\(result.presentations ?? 0) 套演示" : ""
            notice = "抽取完成：\(result.units) 个知识单元、\(result.skills) 个技能\(presentationPart)、\(result.proposals) 个新知识点候选。"
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct UnitDetailSheet: View {
    let unit: KnowledgeUnitItem
    let onChanged: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var busy = false
    @State private var error: String?
    @State private var editing = false
    @State private var title: String
    @State private var summary: String

    init(unit: KnowledgeUnitItem, onChanged: @escaping () -> Void) {
        self.unit = unit
        self.onChanged = onChanged
        _title = State(initialValue: unit.title)
        _summary = State(initialValue: unit.summary)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if editing {
                        TextField("标题", text: $title)
                            .textFieldStyle(.roundedBorder)
                            .font(.title3.bold())
                        TextEditor(text: $summary)
                            .frame(minHeight: 100)
                            .padding(6)
                            .background(Theme.paper)
                            .overlay(
                                RoundedRectangle(cornerRadius: 8).stroke(Theme.line)
                            )
                    } else {
                        Text(title).font(.title3.bold())
                        if !summary.isEmpty {
                            MathText(content: summary).font(.subheadline)
                        }
                    }
                    if !unit.proposedKnowledgePoint.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("新知识点候选").font(.caption.bold())
                            Text(unit.proposedKnowledgePoint).font(.subheadline)
                            if !unit.proposedReason.isEmpty {
                                Text(unit.proposedReason)
                                    .font(.caption)
                                    .foregroundStyle(Theme.muted)
                            }
                            Button {
                                Task { await createPoint() }
                            } label: {
                                Label("创建知识点", systemImage: "plus.circle")
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(busy)
                        }
                        .padding(12)
                        .background(Color.blue.opacity(0.08))
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                    }
                    detailSection("怎么考", [unit.examPattern])
                    detailSection("题目识别信号", unit.signals)
                    detailSection("步骤", unit.steps, ordered: true)
                    detailSection("易错点", unit.pitfalls)
                    detailSection("常见变式", unit.variants)
                    detailSection("出题人怎么设干扰", unit.questionDesign)
                    if !unit.connections.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("关联知识点").font(.caption.bold())
                            ForEach(unit.connections) { item in
                                Text("\(item.relation)：\(item.name)").font(.caption)
                            }
                        }
                    }
                    if let error {
                        Text(error).font(.caption).foregroundStyle(.red)
                    }
                }
                .padding()
            }
            .navigationTitle("知识单元")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if editing {
                        Button("保存") { Task { await save() } }
                            .disabled(busy)
                    } else {
                        Button("编辑") { editing = true }
                    }
                }
            }
        }
    }

    private func detailSection(_ title: String, _ items: [String], ordered: Bool = false) -> some View {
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

    private func save() async {
        busy = true
        defer { busy = false }
        do {
            _ = try await APIClient.shared.updateKnowledgeUnit(
                id: unit.id,
                title: title,
                summary: summary
            )
            editing = false
            error = nil
            onChanged()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func createPoint() async {
        busy = true
        defer { busy = false }
        do {
            let result = try await APIClient.shared.createPointFromUnit(id: unit.id)
            error = nil
            onChanged()
            dismiss()
            _ = result
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct SkillDetailSheet: View {
    let skill: SkillItem
    let onChanged: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var detail: SkillDetailResponse?
    @State private var editing = false
    @State private var name: String
    @State private var summary: String
    @State private var busy = false
    @State private var error: String?

    init(skill: SkillItem, onChanged: @escaping () -> Void) {
        self.skill = skill
        self.onChanged = onChanged
        _name = State(initialValue: skill.name)
        _summary = State(initialValue: skill.summary)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if editing {
                        TextField("技能名称", text: $name)
                            .textFieldStyle(.roundedBorder)
                            .font(.title3.bold())
                        TextEditor(text: $summary)
                            .frame(minHeight: 90)
                            .padding(6)
                            .background(Theme.paper)
                            .overlay(
                                RoundedRectangle(cornerRadius: 8).stroke(Theme.line)
                            )
                    } else {
                        Text(name).font(.title3.bold())
                        if !summary.isEmpty {
                            MathText(content: summary).font(.subheadline)
                        }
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
                    if let source = skill.source, !source.isEmpty {
                        VStack(alignment: .leading, spacing: 3) {
                            Text("技能来源").font(.caption.bold())
                            Text(
                                (source == "huasheng13" ? "花生十三体系" : source)
                                    + (skill.sourceRef.map { " · \($0)" } ?? "")
                            )
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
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
                    if let error {
                        Text(error).font(.caption).foregroundStyle(.red)
                    }
                }
                .padding()
            }
            .navigationTitle("技能详情")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if editing {
                        Button("保存") { Task { await save() } }
                            .disabled(busy)
                    } else {
                        Button("编辑") { editing = true }
                    }
                }
            }
            .task {
                detail = try? await APIClient.shared.skillDetail(id: skill.id)
            }
        }
    }

    private func save() async {
        busy = true
        defer { busy = false }
        do {
            _ = try await APIClient.shared.updateSkill(
                id: skill.id,
                name: name,
                summary: summary
            )
            editing = false
            error = nil
            onChanged()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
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

struct CreateKnowledgeUnitSheet: View {
    let onCreate: (String, String, [String], [String], [String], String) -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var title = ""
    @State private var summary = ""
    @State private var steps = ""
    @State private var pitfalls = ""
    @State private var variants = ""
    @State private var knowledgePoint = ""

    private func lines(_ value: String) -> [String] {
        value
            .split(separator: "\n")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("标题（例：牛吃草的三种变形）", text: $title)
                    TextField("一句话概括", text: $summary)
                    TextField("知识点（可选）", text: $knowledgePoint)
                }
                Section("解题步骤（每行一条）") {
                    TextEditor(text: $steps)
                        .frame(minHeight: 90)
                }
                Section("易错点（每行一条）") {
                    TextEditor(text: $pitfalls)
                        .frame(minHeight: 70)
                }
                Section("变式（每行一条）") {
                    TextEditor(text: $variants)
                        .frame(minHeight: 70)
                }
            }
            .navigationTitle("手动新增")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        onCreate(
                            title.trimmingCharacters(in: .whitespaces),
                            summary.trimmingCharacters(in: .whitespaces),
                            lines(steps),
                            lines(pitfalls),
                            lines(variants),
                            knowledgePoint.trimmingCharacters(in: .whitespaces)
                        )
                    }
                    .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }
}

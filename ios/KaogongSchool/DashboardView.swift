import SwiftUI

struct DashboardView: View {
    @State private var overview: AnalyticsOverview?
    @State private var plan: WeekPlan?
    @State private var usage: UsageSummary?
    @State private var weekly: WeeklyReport?
    @State private var loading = true
    @State private var planGenerating = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if loading {
                        ProgressView("正在统计学情…")
                            .frame(maxWidth: .infinity)
                            .padding(.top, 60)
                    } else if let overview {
                        profileCard(overview)
                        StudyPeriodDashboard()
                        stats(overview.stats)
                        if !overview.modules.isEmpty {
                            moduleCard(overview.modules)
                        }
                        if let trend = overview.trend, !trend.isEmpty {
                            trendCard(trend)
                        }
                        weakPoints(overview.weakPoints)
                        weeklyCard
                        if let mastery = overview.mastery, !mastery.isEmpty {
                            heatmapCard(mastery)
                        }
                        planCard
                        usageCard
                    } else if let error {
                        Text(error)
                            .font(.subheadline)
                            .foregroundStyle(.red)
                            .padding()
                    }
                }
                .padding()
            }
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("学情看板")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    NavigationLink {
                        WeeklyReportView()
                    } label: {
                        Image(systemName: "doc.text")
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    NavigationLink {
                        CostView()
                    } label: {
                        Image(systemName: "wallet.pass")
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await load() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                }
            }
            .task { await load() }
            .refreshable { await load() }
        }
    }

    private func load() async {
        loading = true
        do {
            async let overviewTask = APIClient.shared.analytics()
            async let planTask = APIClient.shared.weekPlan()
            async let usageTask = APIClient.shared.usage()
            async let weeklyTask = APIClient.shared.weeklyReport()
            overview = try await overviewTask
            plan = try await planTask
            usage = try await usageTask
            weekly = try? await weeklyTask
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }

    private func profileCard(_ overview: AnalyticsOverview) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(overview.profile?.name.isEmpty == false ? (overview.profile?.name ?? "同学") : "同学")
                    .font(.headline)
                if let profile = overview.profile, !profile.targetExam.isEmpty {
                    Text(profile.targetExam)
                        .font(.caption2)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Theme.accentSoft)
                        .foregroundStyle(Theme.accent)
                        .clipShape(Capsule())
                }
                Spacer()
                if let days = overview.examCountdownDays {
                    Text(days >= 0 ? "距考试 \(days) 天" : "考试日期已过")
                        .font(.caption)
                        .foregroundStyle(days >= 0 ? Theme.accent : .orange)
                }
            }
            if let profile = overview.profile {
                Text("每天 \(profile.dailyMinutes) 分钟" + (profile.examDate.isEmpty ? "" : " · 考试日期 \(profile.examDate)"))
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
            }
            if let alerts = overview.alerts, !alerts.isEmpty {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(alerts) { alert in
                        HStack(alignment: .top, spacing: 5) {
                            Image(systemName: alert.level == "warning"
                                ? "exclamationmark.triangle.fill" : "target")
                                .font(.caption2)
                                .foregroundStyle(alert.level == "warning" ? .orange : Theme.accent)
                            Text(alert.text)
                                .font(.caption2)
                                .foregroundStyle(alert.level == "warning" ? Color(red: 0.54, green: 0.42, blue: 0.14) : Theme.muted)
                        }
                    }
                }
                .padding(.top, 2)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func moduleCard(_ modules: [AnalyticsOverview.Module]) -> some View {
        let radarModules = modules.filter { $0.subject == "行测" }
        let chartModules = radarModules.isEmpty ? modules : radarModules
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("模块掌握度").font(.headline)
                Spacer()
                Text("0–100").font(.caption2).foregroundStyle(Theme.muted)
            }
            ModuleRadarChart(modules: chartModules)
                .frame(maxWidth: 280, maxHeight: 240)
                .frame(maxWidth: .infinity)
            VStack(spacing: 10) {
                ForEach(modules) { module in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text("\(module.subject) · \(module.module)")
                                .font(.caption.weight(.medium))
                            Spacer()
                            Text(module.score.map { String(format: "%.0f", $0) } ?? "待评估")
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                        }
                        GeometryReader { geometry in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Theme.line.opacity(0.45))
                                Capsule()
                                    .fill(Theme.accent)
                                    .frame(width: geometry.size.width * CGFloat(max(0, min(100, module.score ?? 0)) / 100))
                            }
                        }
                        .frame(height: 6)
                        Text("已练 \(module.practiced ?? 0)/\(module.kpCount ?? 0) 个知识点 · \(module.attempts ?? 0) 题")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func trendCard(_ points: [AnalyticsOverview.TrendPoint]) -> some View {
        let hasAttempts = points.contains { $0.attempts > 0 }
        return VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("最近 14 天得分率").font(.headline)
                Spacer()
                Text("按天统计").font(.caption2).foregroundStyle(Theme.muted)
            }
            HStack(alignment: .bottom, spacing: 4) {
                ForEach(points) { point in
                    VStack(spacing: 4) {
                        GeometryReader { geometry in
                            VStack(spacing: 0) {
                                Spacer(minLength: 0)
                                RoundedRectangle(cornerRadius: 2)
                                    .fill(point.attempts > 0 ? Theme.accent.opacity(0.8) : Theme.line.opacity(0.4))
                                    .frame(
                                        height: point.attempts > 0
                                            ? max(4, geometry.size.height * CGFloat(max(0, min(100, point.accuracy)) / 100))
                                            : 4
                                    )
                            }
                        }
                        .frame(height: 88)
                        Text(point.label)
                            .font(.system(size: 8))
                            .foregroundStyle(Theme.muted)
                            .lineLimit(1)
                            .minimumScaleFactor(0.5)
                    }
                    .frame(maxWidth: .infinity)
                    .accessibilityLabel("\(point.date)，\(point.attempts) 次，得分率 \(Int(point.accuracy))%")
                }
            }
            Text(hasAttempts ? "每根柱 = 当天得分率" : "最近还没有练习记录")
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func heatmapCard(_ items: [AnalyticsOverview.MasteryItem]) -> some View {
        let grouped = Dictionary(grouping: items, by: \.module)
            .sorted { $0.key < $1.key }
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("知识点热力图").font(.headline)
                Spacer()
                Text("颜色越深越熟练").font(.caption2).foregroundStyle(Theme.muted)
            }
            ForEach(grouped, id: \.key) { module, list in
                VStack(alignment: .leading, spacing: 5) {
                    Text(module).font(.caption2.weight(.medium)).foregroundStyle(Theme.muted)
                    LazyVGrid(
                        columns: [GridItem(.adaptive(minimum: 88), spacing: 4, alignment: .leading)],
                        alignment: .leading,
                        spacing: 4
                    ) {
                        ForEach(list) { item in
                            let style = masteryStyle(score: item.score, status: item.status)
                            Text(item.knowledgePointName)
                                .font(.system(size: 10))
                                .lineLimit(1)
                                .padding(.horizontal, 5)
                                .padding(.vertical, 3)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(style.background)
                                .foregroundStyle(style.foreground)
                                .overlay(
                                    RoundedRectangle(cornerRadius: 5).stroke(style.border)
                                )
                                .clipShape(RoundedRectangle(cornerRadius: 5))
                                .accessibilityLabel("\(item.knowledgePointName)，\(item.score.map { "\(Int($0)) 分" } ?? "未练习")")
                        }
                    }
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func masteryStyle(score: Double?, status: String) -> (
        foreground: Color, background: Color, border: Color
    ) {
        guard status != "unpracticed", let score else {
            return (Theme.muted, Theme.line.opacity(0.25), Theme.line.opacity(0.5))
        }
        if score < 40 {
            return (
                Color(red: 0.62, green: 0.18, blue: 0.14),
                Color(red: 0.98, green: 0.91, blue: 0.89),
                Color(red: 0.94, green: 0.76, blue: 0.72)
            )
        }
        if score < 60 {
            return (
                Color(red: 0.54, green: 0.42, blue: 0.14),
                Color(red: 1.0, green: 0.96, blue: 0.87),
                Color(red: 0.94, green: 0.85, blue: 0.66)
            )
        }
        if score < 80 {
            return (
                Color(red: 0.16, green: 0.40, blue: 0.31),
                Color(red: 0.93, green: 0.97, blue: 0.95),
                Color(red: 0.73, green: 0.85, blue: 0.80)
            )
        }
        return (
            Color(red: 0.14, green: 0.36, blue: 0.29),
            Color(red: 0.86, green: 0.94, blue: 0.90),
            Color(red: 0.56, green: 0.75, blue: 0.66)
        )
    }

    private func stats(_ stats: AnalyticsOverview.Stats) -> some View {
        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
            statCard("练习次数", "\(stats.gradedAttempts)", "共 \(stats.questions) 题")
            statCard("累计得分率", "\(Int(stats.accuracy))%", "按已批改试卷")
            statCard("学习时长", "\(stats.studyMinutes) 分钟", "按交卷时间估算")
            statCard(
                "知识点覆盖",
                "\(Int(stats.coverage))%",
                "\(stats.practicedKps)/\(stats.totalKps) 个"
            )
        }
    }

    private func statCard(_ title: String, _ value: String, _ hint: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            Text(value)
                .font(.title3.bold())
                .foregroundStyle(Theme.ink)
            Text(hint)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private func weakPoints(_ points: [AnalyticsOverview.WeakPoint]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("薄弱点")
                .font(.headline)
            if points.isEmpty {
                Text("还没有明显的薄弱点，先做一次诊断卷。")
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
            } else {
                ForEach(points.prefix(5)) { point in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(point.knowledgePointName)
                                .font(.subheadline)
                            Text(point.module)
                                .font(.caption2)
                                .foregroundStyle(Theme.muted)
                        }
                        Spacer()
                        Text(point.score.map { "\(Int($0))" } ?? "待评估")
                            .font(.subheadline.bold())
                            .foregroundStyle(Theme.accent)
                    }
                    .padding(10)
                    .background(Theme.paper)
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.line))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                }
            }
        }
        .padding(14)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private var weeklyCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("本周周报").font(.headline)
                Spacer()
                NavigationLink("查看详情") {
                    WeeklyReportView()
                }
                .font(.caption)
            }
            if let weekly {
                Text("\(weekly.period_start) ~ \(weekly.period_end)")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
                Text(weekly.summary)
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                    .lineLimit(3)
                HStack(spacing: 12) {
                    Text("\(weekly.questions) 题")
                    Text("得分率 \(String(format: "%.0f%%", weekly.accuracy))")
                    Text("错题 \(weekly.wrong_count)")
                    Text("计划 \(weekly.plan_done)/\(weekly.plan_total)")
                }
                .font(.caption2)
                .foregroundStyle(Theme.ink)
            } else {
                Text("还没有周报。完成一次练习后，这里会自动生成本周总结。")
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private var planCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text("本周计划")
                    .font(.headline)
                Spacer()
                if planGenerating {
                    ProgressView().controlSize(.small)
                } else {
                    Button(plan?.tasks.isEmpty == false ? "重新生成" : "生成本周计划") {
                        Task { await generatePlan() }
                    }
                    .font(.caption)
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
            }
            if let plan {
                Text(plan.goal)
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
                Text("完成 \(plan.adherence.done)/\(plan.adherence.total)")
                    .font(.caption2)
                    .foregroundStyle(Theme.muted)
                ForEach(plan.tasks.prefix(8)) { task in
                    Button {
                        Task { await toggle(task) }
                    } label: {
                        HStack(alignment: .top, spacing: 8) {
                            Image(systemName: task.status == "done"
                                ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(
                                    task.status == "done" ? Theme.accent : Theme.muted
                                )
                            VStack(alignment: .leading, spacing: 2) {
                                Text(task.title)
                                    .font(.subheadline)
                                    .strikethrough(task.status == "done")
                                Text("\(task.date) · \(task.minutes) 分钟")
                                    .font(.caption2)
                                    .foregroundStyle(Theme.muted)
                            }
                            Spacer()
                        }
                    }
                    .buttonStyle(.plain)
                }
            } else {
                Text("还没有本周计划。点右上方「生成本周计划」，会按薄弱点和复习到期自动安排。")
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
            }
        }
        .padding(14)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private var usageCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("模型用量")
                .font(.headline)
            if let usage, usage.totals.totalTokens > 0 {
                HStack(spacing: 18) {
                    usageStat("调用", "\(usage.totals.requests)")
                    usageStat("Token", "\(usage.totals.totalTokens)")
                    usageStat("成本", usage.totals.cost > 0
                        ? String(format: "¥%.2f", usage.totals.cost) : "—")
                }
                ForEach(usage.byRole.prefix(4)) { role in
                    HStack {
                        Text(role.roleLabel)
                            .font(.caption)
                        Spacer()
                        Text("\(role.totalTokens) token")
                            .font(.caption2)
                            .foregroundStyle(Theme.muted)
                    }
                }
            } else {
                Text("还没有真实模型用量；演示模式不产生 token。")
                    .font(.caption)
                    .foregroundStyle(Theme.muted)
            }
        }
        .padding(14)
        .background(Theme.paper)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.line))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func usageStat(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(Theme.muted)
            Text(value)
                .font(.subheadline.bold())
        }
    }

    private func toggle(_ task: WeekPlan.Task) async {
        do {
            try await APIClient.shared.toggleTask(
                id: task.id,
                done: task.status != "done"
            )
            plan = try await APIClient.shared.weekPlan()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func generatePlan() async {
        planGenerating = true
        error = nil
        defer { planGenerating = false }
        do {
            plan = try await APIClient.shared.generateWeekPlan()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct ModuleRadarChart: View {
    let modules: [AnalyticsOverview.Module]

    private func point(
        value: Double, index: Int, count: Int, center: CGPoint, radius: CGFloat
    ) -> CGPoint {
        let angle = -CGFloat.pi / 2 + 2 * CGFloat.pi * CGFloat(index) / CGFloat(max(count, 1))
        let distance = radius * CGFloat(max(0, min(100, value)) / 100)
        return CGPoint(
            x: center.x + cos(angle) * distance,
            y: center.y + sin(angle) * distance
        )
    }

    private func fullPoint(
        index: Int, count: Int, center: CGPoint, radius: CGFloat
    ) -> CGPoint {
        point(value: 100, index: index, count: count, center: center, radius: radius)
    }

    var body: some View {
        GeometryReader { geometry in
            let side = min(geometry.size.width, geometry.size.height)
            let center = CGPoint(x: geometry.size.width / 2, y: geometry.size.height / 2)
            let radius = side * 0.32
            let count = max(modules.count, 1)
            ZStack {
                Canvas { context, _ in
                    for scale in [0.25, 0.5, 0.75, 1.0] {
                        var ring = Path()
                        for index in 0..<count {
                            let p = point(
                                value: 100 * scale, index: index, count: count,
                                center: center, radius: radius
                            )
                            if index == 0 { ring.move(to: p) } else { ring.addLine(to: p) }
                        }
                        ring.closeSubpath()
                        context.stroke(ring, with: .color(Theme.line), lineWidth: 1)
                    }
                    for index in 0..<count {
                        var spoke = Path()
                        spoke.move(to: center)
                        spoke.addLine(to: fullPoint(index: index, count: count, center: center, radius: radius))
                        context.stroke(spoke, with: .color(Theme.line), lineWidth: 1)
                    }
                    if !modules.isEmpty {
                        var shape = Path()
                        for (index, module) in modules.enumerated() {
                            let p = point(
                                value: module.score ?? 0, index: index, count: count,
                                center: center, radius: radius
                            )
                            if index == 0 { shape.move(to: p) } else { shape.addLine(to: p) }
                        }
                        shape.closeSubpath()
                        context.fill(shape, with: .color(Theme.accent.opacity(0.16)))
                        context.stroke(shape, with: .color(Theme.accent), lineWidth: 2)
                        for (index, module) in modules.enumerated() {
                            let p = point(
                                value: module.score ?? 0, index: index, count: count,
                                center: center, radius: radius
                            )
                            context.fill(
                                Path(ellipseIn: CGRect(x: p.x - 3, y: p.y - 3, width: 6, height: 6)),
                                with: .color(Theme.accent)
                            )
                        }
                    }
                }
                ForEach(Array(modules.enumerated()), id: \.element.id) { index, module in
                    let labelPoint = point(
                        value: 100, index: index, count: count, center: center,
                        radius: radius + 22
                    )
                    Text(module.module)
                        .font(.system(size: 10))
                        .foregroundStyle(Theme.muted)
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                        .frame(maxWidth: 72)
                        .position(labelPoint)
                }
                if !modules.contains(where: { ($0.score ?? 0) > 0 }) {
                    Text("还没有模块数据")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
            }
        }
        .frame(minHeight: 200)
    }
}

private struct StudyPeriodSnapshot: Decodable {
    let timezone: String
    let current: StudyTotals
    let previous: StudyTotals
}

private struct StudyTotals: Decodable {
    struct Evidence: Decodable {
        let attempt_id: String
        let title: String
    }

    struct Mistake: Decodable, Hashable {
        let attempt_id: String
        let question_id: String
    }

    let start: String
    let end: String
    let attempts: Int
    let answered: Int
    let graded: Int
    let blank: Int
    let ungradable: Int
    let objective_answered: Int
    let objective_accuracy: Double?
    let score_rate: Double?
    let active_seconds: Double
    let attempt_evidence: [Evidence]
    let mistake_evidence: [Mistake]
}

private struct StudyReportJob: Decodable, Identifiable {
    struct Interpretation: Decodable {
        let mode: String
        let text: String
    }

    let id: String
    let status: String
    let stage: String
    let start: String
    let end: String
    let snapshot: StudyPeriodSnapshot?
    let interpretation: Interpretation?
    let error: String
}

private struct StudyPeriodDashboard: View {
    @AppStorage("userId") private var userId = "local-user"
    @State private var days = 30
    @State private var start = Date.now
    @State private var end = Date.now
    @State private var period: StudyPeriodSnapshot?
    @State private var reports: [StudyReportJob] = []
    @State private var busy = false
    @State private var error: String?

    private let endpoint = "/api/analytics/study-reports"

    private var filter: [String: String] {
        if days != 0 {
            return ["user_id": userId, "days": String(days)]
        }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return ["user_id": userId, "start": formatter.string(from: start), "end": formatter.string(from: end)]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("阶段学情").font(.headline)
            Picker("统计范围", selection: $days) {
                Text("近 30 天").tag(30)
                Text("近 7 天").tag(7)
                Text("自定义").tag(0)
            }
            .pickerStyle(.segmented)
            if days == 0 {
                DatePicker("开始日期", selection: $start, displayedComponents: .date)
                DatePicker("结束日期", selection: $end, displayedComponents: .date)
            }
            if let period {
                totals("当前期间 · \(period.timezone)", period.current)
                totals("上一等长期间", period.previous)
            }
            Button("生成阶段报告") { Task { await submit() } }
                .buttonStyle(.borderedProminent)
                .disabled(busy || period == nil)
            if let error {
                Text(error).foregroundStyle(.red).font(.footnote)
            }
            ForEach(reports) { report in
                DisclosureGroup(reportTitle(report)) {
                    if let snapshot = report.snapshot {
                        totals("报告快照", snapshot.current)
                        totals("上一等长期间", snapshot.previous)
                        ForEach(snapshot.current.attempt_evidence, id: \.attempt_id) { evidence in
                            NavigationLink(evidence.title) { ReportView(attemptId: evidence.attempt_id) }
                        }
                        ForEach(snapshot.current.mistake_evidence, id: \.self) { mistake in
                            NavigationLink("查看错题") {
                                ReportView(attemptId: mistake.attempt_id, focusedQuestionId: mistake.question_id)
                            }
                        }
                    }
                    if let interpretation = report.interpretation {
                        if interpretation.mode == "dsh" {
                            Text("由 DeepSeek Harness 解读").font(.caption).foregroundStyle(Theme.muted)
                            MarkdownText(content: interpretation.text).font(.subheadline)
                        } else {
                            Text(interpretation.text).font(.subheadline)
                        }
                    }
                    if !report.error.isEmpty { Text(report.error).font(.footnote) }
                    if report.status == "failed" || report.status == "completed" && report.interpretation?.mode == "statistics" {
                        Button(report.snapshot == nil ? "重试报告" : "重试解读") {
                            Task { await submit(report) }
                        }
                        .disabled(busy)
                    }
                }
            }
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.paper, in: RoundedRectangle(cornerRadius: 12))
        .task(id: filter) {
            period = nil
            error = nil
            do {
                let snapshot: StudyPeriodSnapshot = try await APIClient.shared.get(
                    "/api/analytics/study-period", query: filter
                )
                if !Task.isCancelled { period = snapshot }
            } catch {
                if !Task.isCancelled { self.error = error.localizedDescription }
            }
        }
        .task(id: userId) {
            reports = []
            while !Task.isCancelled {
                do {
                    let items: [StudyReportJob] = try await APIClient.shared.get(endpoint, query: ["user_id": userId])
                    if !Task.isCancelled { reports = items }
                } catch {
                    if !Task.isCancelled { self.error = error.localizedDescription }
                }
                try? await Task.sleep(for: .seconds(4))
            }
        }
    }

    private func reportTitle(_ report: StudyReportJob) -> String {
        let status: String
        switch (report.status, report.stage) {
        case ("completed", _): status = "已发布"
        case ("failed", _): status = "待重试"
        case (_, "snapshot"): status = "统计中"
        case (_, "interpretation"): status = "生成解读中"
        default: status = "发布中"
        }
        return "阶段报告 \(report.start) 至 \(report.end) · \(status)"
    }

    private func totals(_ label: String, _ value: StudyTotals) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label).fontWeight(.semibold)
            Text("\(value.start) 至 \(value.end)")
            Text("客观正确率 \(percent(value.objective_accuracy))（\(value.objective_answered) 题） · 得分率 \(percent(value.score_rate))")
            Text("\(value.attempts) 份答卷 · 已作答 \(value.answered) · 已评分 \(value.graded) · 空题 \(value.blank) · 无法评分 \(value.ungradable) · 用时 \(Int((value.active_seconds / 60).rounded())) 分钟")
        }
        .font(.footnote)
    }

    private func percent(_ value: Double?) -> String {
        value.map { $0.formatted() + "%" } ?? "—"
    }

    private func submit(_ report: StudyReportJob? = nil) async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            let path = report.map { "\(endpoint)/\($0.id)/retry" } ?? endpoint
            let query = period.map {
                ["user_id": userId, "start": $0.current.start, "end": $0.current.end, "timezone": $0.timezone]
            } ?? filter
            let data: StudyReportJob = try await APIClient.shared.send(path, method: "POST", query: query, json: [:])
            reports.removeAll { $0.id == data.id }
            reports.insert(data, at: 0)
        } catch {
            self.error = error.localizedDescription
        }
    }
}

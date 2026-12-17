import SwiftUI

struct DashboardView: View {
    @State private var overview: AnalyticsOverview?
    @State private var plan: WeekPlan?
    @State private var usage: UsageSummary?
    @State private var loading = true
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
                        StudyPeriodDashboard()
                        stats(overview.stats)
                        weakPoints(overview.weakPoints)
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
            overview = try await overviewTask
            plan = try await planTask
            usage = try await usageTask
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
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

    private var planCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("本周计划")
                    .font(.headline)
                Spacer()
                if let plan {
                    Text("\(plan.adherence.done)/\(plan.adherence.total)")
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                }
            }
            if let plan {
                Text(plan.goal)
                    .font(.caption)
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
                Text("还没有本周计划。可以在对话里让督导老师生成。")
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

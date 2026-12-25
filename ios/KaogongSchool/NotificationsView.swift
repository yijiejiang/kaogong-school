import SwiftUI

/// 通知中心：督导老师到点提醒今天的学习任务。
struct NotificationsView: View {
    @State private var items: [NotificationItem] = []
    @State private var unread = 0
    @State private var loading = true
    @State private var error: String?

    var body: some View {
        List {
            if let error {
                Section {
                    Text(error).font(.caption).foregroundStyle(.red)
                }
            }
            if loading {
                ProgressView("加载中…")
            } else if items.isEmpty {
                ContentUnavailableView(
                    "暂无通知",
                    systemImage: "bell.slash",
                    description: Text("到点后督导老师会提醒今天的学习任务。")
                )
            } else {
                ForEach(items) { item in
                    if let attemptId = reportAttemptId(item.link) {
                        NavigationLink {
                            ReportView(attemptId: attemptId)
                        } label: {
                            notificationRow(item)
                        }
                        .simultaneousGesture(TapGesture().onEnded {
                            Task { await markRead(item) }
                        })
                    } else if let link = item.link, !link.isEmpty,
                              let url = APIClient.shared.frameURL(link) {
                        Link(destination: url) {
                            notificationRow(item)
                        }
                        .simultaneousGesture(TapGesture().onEnded {
                            Task { await markRead(item) }
                        })
                    } else {
                        Button {
                            Task { await markRead(item) }
                        } label: {
                            notificationRow(item)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .themeScreenBackground()
        .navigationTitle("通知")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if unread > 0 {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("全部已读") { Task { await markAll() } }
                }
            }
        }
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        do {
            let data = try await APIClient.shared.notifications()
            items = data.items
            unread = data.unread
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }

    private func notificationRow(_ item: NotificationItem) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                if !item.read {
                    Circle()
                        .fill(Theme.accent)
                        .frame(width: 6, height: 6)
                }
                Text(item.title)
                    .font(.subheadline.weight(item.read ? .regular : .semibold))
                    .foregroundStyle(Theme.ink)
                Spacer()
                if let link = item.link, !link.isEmpty {
                    Image(systemName: "chevron.right")
                        .font(.caption2)
                        .foregroundStyle(Theme.muted)
                }
            }
            Text(item.body)
                .font(.caption)
                .foregroundStyle(Theme.muted)
            Text(item.created_at.prefix(16).replacingOccurrences(of: "T", with: " "))
                .font(.caption2)
                .foregroundStyle(Theme.muted)
        }
        .padding(.vertical, 2)
    }

    /// 把 Web 端通知链接 `/exams/{exam}/report/{attempt}` 映射到原生报告页。
    private func reportAttemptId(_ link: String?) -> String? {
        guard let link, !link.isEmpty else { return nil }
        let parts = link.split(separator: "/").map(String.init)
        guard parts.count >= 5, parts[0] == "exams", parts[2] == "report" else {
            return nil
        }
        return parts[4].components(separatedBy: CharacterSet(charactersIn: "?#")).first
    }

    private func markRead(_ item: NotificationItem) async {
        guard !item.read else { return }
        do {
            try await APIClient.shared.markNotificationRead(id: item.id)
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func markAll() async {
        do {
            try await APIClient.shared.markAllNotificationsRead()
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

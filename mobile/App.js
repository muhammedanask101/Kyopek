import AsyncStorage from "@react-native-async-storage/async-storage";
import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

const STORAGE_KEY = "vibe_architecture_mobile_session";

const DEFAULT_API_BASE = process.env.EXPO_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000";

const DEFAULT_FORM = {
  title: "",
  category: "interiors",
  property_type: "apartment",
  location: "Bengaluru",
  budget_inr: "",
  timeline: "",
  style_notes: "",
  spaces: "Living room, Primary bedroom, Kitchen",
  room_count: "",
  area_sqft: "",
  description: "",
};

const CATEGORY_OPTIONS = [
  { value: "interiors", label: "Interiors" },
  { value: "renovation", label: "Renovation" },
  { value: "new_build", label: "New Build" },
  { value: "commercial", label: "Commercial" },
];

const ASSET_OPTIONS = [
  { value: "reference", label: "Reference" },
  { value: "photo", label: "Photo" },
  { value: "pdf", label: "PDF" },
  { value: "measurement", label: "Measurement" },
];

export default function App() {
  const [apiBase, setApiBase] = useState(DEFAULT_API_BASE);
  const [form, setForm] = useState(DEFAULT_FORM);
  const [session, setSession] = useState(null);
  const [workspace, setWorkspace] = useState(null);
  const [message, setMessage] = useState("");
  const [asset, setAsset] = useState({ kind: "reference", title: "", url: "", notes: "" });
  const [signerName, setSignerName] = useState("");
  const [loading, setLoading] = useState(false);
  const [booting, setBooting] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    loadStoredSession();
  }, []);

  useEffect(() => {
    if (!session?.projectId || !session?.token) return;
    refreshWorkspace(session);
  }, [session]);

  async function loadStoredSession() {
    try {
      const raw = await AsyncStorage.getItem(STORAGE_KEY);
      if (!raw) {
        setBooting(false);
        return;
      }
      const parsed = JSON.parse(raw);
      if (parsed?.apiBase) {
        setApiBase(parsed.apiBase);
      }
      if (parsed?.projectId && parsed?.token) {
        setSession({ projectId: parsed.projectId, token: parsed.token });
      }
    } catch {
      setError("Could not restore the saved mobile session.");
    } finally {
      setBooting(false);
    }
  }

  async function persistSession(nextSession, nextApiBase = apiBase) {
    const payload = {
      apiBase: nextApiBase,
      projectId: nextSession?.projectId || "",
      token: nextSession?.token || "",
    };
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
  }

  async function clearSession() {
    await AsyncStorage.removeItem(STORAGE_KEY);
    setSession(null);
    setWorkspace(null);
    setSignerName("");
  }

  async function apiRequest(path, { method = "GET", body } = {}) {
    const response = await fetch(`${apiBase}${path}`, {
      method,
      headers: {
        "Content-Type": "application/json",
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await response.text();
    let payload = null;
    try {
      payload = text ? JSON.parse(text) : null;
    } catch {
      payload = { detail: text };
    }
    if (!response.ok) {
      throw new Error(payload?.error || payload?.detail || `Request failed with status ${response.status}`);
    }
    return payload?.data ?? payload;
  }

  async function refreshWorkspace(activeSession = session) {
    if (!activeSession?.projectId || !activeSession?.token) return;
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest(`/api/v2/projects/${activeSession.projectId}?token=${encodeURIComponent(activeSession.token)}`);
      setWorkspace(data);
    } catch (err) {
      setError(err.message || "Could not load the workspace.");
    } finally {
      setLoading(false);
    }
  }

  async function createProject() {
    setLoading(true);
    setError("");
    try {
      const payload = {
        ...form,
        spaces: form.spaces
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean),
      };
      const data = await apiRequest("/api/v2/projects", { method: "POST", body: payload });
      const nextSession = { projectId: data.project.project_id, token: data.access_token };
      await persistSession(nextSession);
      setSession(nextSession);
      setWorkspace(data);
    } catch (err) {
      setError(err.message || "Could not create the project.");
    } finally {
      setLoading(false);
    }
  }

  async function runProjectAction(path, body, reset) {
    if (!session?.projectId || !session?.token) return;
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest(path, { method: "POST", body });
      setWorkspace(data);
      if (reset) reset();
      await persistSession(session);
    } catch (err) {
      setError(err.message || "Action failed.");
    } finally {
      setLoading(false);
    }
  }

  const latestOffer = workspace?.contract_offers?.[0] || null;

  if (booting) {
    return (
      <SafeAreaView style={styles.bootScreen}>
        <StatusBar style="dark" />
        <ActivityIndicator color="#1a5349" size="large" />
        <Text style={styles.bootText}>Restoring your Vibe Architecture workspace...</Text>
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={styles.screen}>
      <StatusBar style="dark" />
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.heroCard}>
          <Text style={styles.eyebrow}>Vibe Architecture Mobile</Text>
          <Text style={styles.heroTitle}>Shape the design on your phone. Move to build when it feels right.</Text>
          <Text style={styles.heroBody}>
            This mobile app is customer-scoped. It talks directly to the new project workspace runtime, keeps your private project token on-device, and lets you continue a project without desktop-only friction.
          </Text>
          <View style={styles.actionRow}>
            <Button title="Refresh" tone="secondary" onPress={() => refreshWorkspace()} disabled={!session || loading} />
            <Button
              title={session ? "Reset Project" : "Start Project"}
              onPress={session ? clearSession : createProject}
              disabled={loading}
            />
          </View>
        </View>

        {error ? <Notice tone="error" text={error} /> : null}
        {loading ? <Notice tone="neutral" text="Syncing with the project workspace..." /> : null}

        <Card title="Backend">
          <Label text="API Base URL" />
          <TextInput
            autoCapitalize="none"
            autoCorrect={false}
            onBlur={() => persistSession(session, apiBase).catch(() => {})}
            onChangeText={setApiBase}
            placeholder="http://192.168.x.x:8000"
            placeholderTextColor="#8d8f86"
            style={styles.input}
            value={apiBase}
          />
          <Text style={styles.fieldHint}>
            Use a LAN URL when testing on a physical device. The saved project token stays local to this app.
          </Text>
        </Card>

        {!workspace ? (
          <Card title="Start a Project" subtitle="Create the consumer workspace before you start chatting with the design agent.">
            <Field label="Project title">
              <TextInput
                onChangeText={(value) => setForm((state) => ({ ...state, title: value }))}
                placeholder="Earthy monsoon-safe apartment reset"
                placeholderTextColor="#8d8f86"
                style={styles.input}
                value={form.title}
              />
            </Field>
            <Field label="Category">
              <OptionRow options={CATEGORY_OPTIONS} selected={form.category} onSelect={(value) => setForm((state) => ({ ...state, category: value }))} />
            </Field>
            <TwoColumn>
              <Field label="Property type">
                <TextInput
                  onChangeText={(value) => setForm((state) => ({ ...state, property_type: value }))}
                  placeholder="Apartment / villa / office"
                  placeholderTextColor="#8d8f86"
                  style={styles.input}
                  value={form.property_type}
                />
              </Field>
              <Field label="Location">
                <TextInput onChangeText={(value) => setForm((state) => ({ ...state, location: value }))} placeholderTextColor="#8d8f86" style={styles.input} value={form.location} />
              </Field>
            </TwoColumn>
            <TwoColumn>
              <Field label="Budget (INR)">
                <TextInput onChangeText={(value) => setForm((state) => ({ ...state, budget_inr: value }))} placeholder="3500000" placeholderTextColor="#8d8f86" style={styles.input} value={form.budget_inr} />
              </Field>
              <Field label="Timeline">
                <TextInput onChangeText={(value) => setForm((state) => ({ ...state, timeline: value }))} placeholder="16 weeks" placeholderTextColor="#8d8f86" style={styles.input} value={form.timeline} />
              </Field>
            </TwoColumn>
            <Field label="Spaces">
              <TextInput onChangeText={(value) => setForm((state) => ({ ...state, spaces: value }))} placeholderTextColor="#8d8f86" style={styles.input} value={form.spaces} />
            </Field>
            <TwoColumn>
              <Field label="Room count">
                <TextInput onChangeText={(value) => setForm((state) => ({ ...state, room_count: value }))} placeholderTextColor="#8d8f86" style={styles.input} value={form.room_count} />
              </Field>
              <Field label="Area (sq ft)">
                <TextInput onChangeText={(value) => setForm((state) => ({ ...state, area_sqft: value }))} placeholderTextColor="#8d8f86" style={styles.input} value={form.area_sqft} />
              </Field>
            </TwoColumn>
            <Field label="Style notes">
              <TextInput
                multiline
                onChangeText={(value) => setForm((state) => ({ ...state, style_notes: value }))}
                placeholder="Warm modern, calmer lighting, premium primary suite, concealed storage, no visual clutter..."
                placeholderTextColor="#8d8f86"
                style={[styles.input, styles.textArea]}
                textAlignVertical="top"
                value={form.style_notes}
              />
            </Field>
            <Field label="Project brief">
              <TextInput
                multiline
                onChangeText={(value) => setForm((state) => ({ ...state, description: value }))}
                placeholder="Describe what should change, what must stay, what the pain points are, and what success looks like."
                placeholderTextColor="#8d8f86"
                style={[styles.input, styles.textArea]}
                textAlignVertical="top"
                value={form.description}
              />
            </Field>
            <Button title="Create Project" onPress={createProject} disabled={loading} />
          </Card>
        ) : (
          <>
            <Card title={workspace.project.title} subtitle={`${workspace.project.category_label} | ${workspace.project.location}`}>
              <View style={styles.metricsGrid}>
                <Metric label="Project" value={workspace.project.status} />
                <Metric label="Review" value={workspace.project.reviewer_status} />
                <Metric label="Client" value={workspace.project.client_approval.status} />
                <Metric label="Handoff" value={workspace.project.handoff_status} />
              </View>
              <Text style={styles.projectMeta}>
                Budget: {workspace.project.budget?.target_inr || "Not set"} | Timeline: {workspace.project.budget?.timeline || "Not set"}
              </Text>
            </Card>

            <Card title="Conversation" subtitle="Drive the project by chatting in plain language.">
              {(workspace.messages || []).length ? (
                workspace.messages.map((row) => (
                  <View key={row.message_id} style={styles.messageCard}>
                    <Text style={styles.messageAuthor}>{row.author}</Text>
                    <Text style={styles.messageBody}>{row.content}</Text>
                  </View>
                ))
              ) : (
                <Text style={styles.emptyText}>No messages yet. Start by describing the vibe, the problems, and the constraints.</Text>
              )}
              <TextInput
                multiline
                onChangeText={setMessage}
                placeholder="Example: I want a calm earthy living room with concealed storage, more tactile materials, and a hotel-like primary suite."
                placeholderTextColor="#8d8f86"
                style={[styles.input, styles.textArea]}
                textAlignVertical="top"
                value={message}
              />
              <Button
                title="Send Message"
                onPress={() => runProjectAction(`/api/v2/projects/${session.projectId}/messages`, { token: session.token, content: message }, () => setMessage(""))}
                disabled={loading || !message.trim()}
              />
            </Card>

            <Card title="References" subtitle="Attach notes, links, measurements, or document references to keep the agent grounded.">
              {(workspace.assets || []).length ? (
                workspace.assets.map((row) => (
                  <View key={row.asset_id} style={styles.referenceCard}>
                    <Text style={styles.referenceKind}>{row.kind}</Text>
                    <Text style={styles.referenceTitle}>{row.title}</Text>
                    {row.notes ? <Text style={styles.referenceBody}>{row.notes}</Text> : null}
                  </View>
                ))
              ) : (
                <Text style={styles.emptyText}>No references yet. Add photos, PDFs, measurement notes, or inspiration links.</Text>
              )}
              <Field label="Reference type">
                <OptionRow options={ASSET_OPTIONS} selected={asset.kind} onSelect={(value) => setAsset((state) => ({ ...state, kind: value }))} />
              </Field>
              <Field label="Title">
                <TextInput onChangeText={(value) => setAsset((state) => ({ ...state, title: value }))} placeholderTextColor="#8d8f86" style={styles.input} value={asset.title} />
              </Field>
              <Field label="URL">
                <TextInput autoCapitalize="none" onChangeText={(value) => setAsset((state) => ({ ...state, url: value }))} placeholder="Optional link" placeholderTextColor="#8d8f86" style={styles.input} value={asset.url} />
              </Field>
              <Field label="Notes">
                <TextInput onChangeText={(value) => setAsset((state) => ({ ...state, notes: value }))} placeholder="What should the agent notice?" placeholderTextColor="#8d8f86" style={styles.input} value={asset.notes} />
              </Field>
              <Button
                title="Add Reference"
                tone="secondary"
                onPress={() =>
                  runProjectAction(`/api/v2/projects/${session.projectId}/assets`, { token: session.token, ...asset }, () =>
                    setAsset({ kind: "reference", title: "", url: "", notes: "" })
                  )
                }
                disabled={loading}
              />
            </Card>

            <Card title="Generate and Review" subtitle="Turn the vibe into a package, then send it into the internal review gate.">
              <View style={styles.actionStack}>
                <Button title="Generate Package" onPress={() => runProjectAction(`/api/v2/projects/${session.projectId}/generate`, { token: session.token, mode: "package" })} disabled={loading} />
                <Button title="Submit for Review" tone="secondary" onPress={() => runProjectAction(`/api/v2/projects/${session.projectId}/review/submit`, { token: session.token })} disabled={loading} />
              </View>
            </Card>

            <Card title="Design Brief" subtitle="Current synthesized direction from the project workspace.">
              {workspace.design_brief?.headline ? (
                <>
                  <Text style={styles.briefHeadline}>{workspace.design_brief.headline}</Text>
                  <Text style={styles.briefSummary}>{workspace.design_brief.summary}</Text>
                  {workspace.design_brief.project_story ? <Text style={styles.briefStory}>{workspace.design_brief.project_story}</Text> : null}
                </>
              ) : (
                <Text style={styles.emptyText}>Nothing generated yet. Create context in the workspace and run package generation.</Text>
              )}
            </Card>

            <Card title="Construction Package" subtitle="This is what the reviewer will approve before contractor outreach.">
              {workspace.construction_package?.design_direction ? (
                <>
                  <Text style={styles.packageTitle}>{workspace.construction_package.design_direction.headline}</Text>
                  <Text style={styles.packageBody}>{workspace.construction_package.design_direction.summary}</Text>
                  <MiniSection title="Deliverables" items={workspace.construction_package.deliverables} />
                  <MiniSection title="Execution Scope" items={workspace.construction_package.execution_scope} />
                  <MiniSection title="Dependencies" items={workspace.construction_package.dependencies} />
                  <MiniSection title="Exclusions" items={workspace.construction_package.exclusions} />
                  <MiniSection
                    title="Checklist"
                    items={workspace.construction_package.reviewer_checklist?.pending_items || []}
                    emptyLabel="The deterministic reviewer checklist currently passes."
                  />
                </>
              ) : (
                <Text style={styles.emptyText}>Generate the package to see the execution brief, assumptions, and exclusions.</Text>
              )}
            </Card>

            <Card title="Move Forward" subtitle="Client approval is explicit. After that, the reviewer can issue a contractor offer.">
              <Field label="Signer name">
                <TextInput onChangeText={setSignerName} placeholder="Client signer name" placeholderTextColor="#8d8f86" style={styles.input} value={signerName} />
              </Field>
              <Button
                title="Approve Contractor Handoff"
                onPress={() => runProjectAction(`/api/v2/projects/${session.projectId}/client-approval`, { token: session.token, approved: true, signer_name: signerName })}
                disabled={loading || workspace.project.reviewer_status !== "approved"}
              />
              {workspace.project.reviewer_status !== "approved" ? (
                <Text style={styles.fieldHint}>The reviewer must approve the construction package before you can move forward.</Text>
              ) : null}
              {latestOffer ? (
                <View style={styles.offerCard}>
                  <Text style={styles.offerLabel}>Latest Offer</Text>
                  <Text style={styles.offerState}>{latestOffer.state}</Text>
                  <Text style={styles.offerSummary}>{latestOffer.summary}</Text>
                  <Button
                    title="Sign Latest Offer"
                    tone="secondary"
                    onPress={() =>
                      runProjectAction(`/api/v2/contract-offers/${latestOffer.offer_id}/client-sign`, {
                        project_token: session.token,
                        signer_name: signerName || "Client",
                      })
                    }
                    disabled={loading || latestOffer.state !== "drafted"}
                  />
                </View>
              ) : (
                <Text style={styles.emptyText}>No contractor offer has been issued yet. Once the reviewer creates one, it will appear here.</Text>
              )}
            </Card>
          </>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

function Button({ title, onPress, tone = "primary", disabled = false }) {
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      style={({ pressed }) => [
        styles.button,
        tone === "secondary" ? styles.buttonSecondary : styles.buttonPrimary,
        (pressed || disabled) && styles.buttonMuted,
      ]}
    >
      <Text style={tone === "secondary" ? styles.buttonTextSecondary : styles.buttonTextPrimary}>{title}</Text>
    </Pressable>
  );
}

function Card({ title, subtitle, children }) {
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>{title}</Text>
      {subtitle ? <Text style={styles.cardSubtitle}>{subtitle}</Text> : null}
      <View style={styles.cardBody}>{children}</View>
    </View>
  );
}

function Field({ label, children }) {
  return (
    <View style={styles.field}>
      <Text style={styles.fieldLabel}>{label}</Text>
      {children}
    </View>
  );
}

function Label({ text }) {
  return <Text style={styles.fieldLabel}>{text}</Text>;
}

function Notice({ tone, text }) {
  const style = tone === "error" ? styles.noticeError : styles.noticeNeutral;
  return (
    <View style={[styles.notice, style]}>
      <Text style={styles.noticeText}>{text}</Text>
    </View>
  );
}

function Metric({ label, value }) {
  return (
    <View style={styles.metricCard}>
      <Text style={styles.metricLabel}>{label}</Text>
      <Text style={styles.metricValue}>{String(value || "").replaceAll("_", " ")}</Text>
    </View>
  );
}

function OptionRow({ options, selected, onSelect }) {
  return (
    <View style={styles.optionRow}>
      {options.map((option) => {
        const active = option.value === selected;
        return (
          <Pressable key={option.value} onPress={() => onSelect(option.value)} style={[styles.optionChip, active && styles.optionChipActive]}>
            <Text style={[styles.optionChipText, active && styles.optionChipTextActive]}>{option.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

function MiniSection({ title, items, emptyLabel = "No items yet." }) {
  const rows = items || [];
  return (
    <View style={styles.miniSection}>
      <Text style={styles.miniSectionTitle}>{title}</Text>
      {(rows.length ? rows : [emptyLabel]).map((item, index) => (
        <Text key={`${title}-${index}`} style={styles.miniSectionItem}>
          {item}
        </Text>
      ))}
    </View>
  );
}

function TwoColumn({ children }) {
  return <View style={styles.twoColumn}>{children}</View>;
}

const styles = StyleSheet.create({
  screen: {
    flex: 1,
    backgroundColor: "#efe9df",
  },
  bootScreen: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "#efe9df",
    gap: 14,
  },
  bootText: {
    color: "#31453f",
    fontSize: 15,
    fontWeight: "600",
  },
  content: {
    paddingHorizontal: 18,
    paddingTop: 12,
    paddingBottom: 36,
    gap: 16,
  },
  heroCard: {
    backgroundColor: "#fbf5ec",
    borderRadius: 28,
    padding: 22,
    borderWidth: 1,
    borderColor: "#f1e5d4",
    shadowColor: "#1e2a25",
    shadowOpacity: 0.08,
    shadowOffset: { width: 0, height: 10 },
    shadowRadius: 24,
    elevation: 4,
  },
  eyebrow: {
    color: "#7e8078",
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 2,
    textTransform: "uppercase",
  },
  heroTitle: {
    marginTop: 10,
    color: "#16211e",
    fontSize: 34,
    lineHeight: 36,
    fontWeight: "800",
  },
  heroBody: {
    marginTop: 14,
    color: "#56635d",
    fontSize: 15,
    lineHeight: 24,
  },
  actionRow: {
    flexDirection: "row",
    gap: 10,
    marginTop: 18,
  },
  notice: {
    borderRadius: 18,
    paddingHorizontal: 16,
    paddingVertical: 14,
  },
  noticeError: {
    backgroundColor: "#fff0eb",
    borderWidth: 1,
    borderColor: "#efc7ba",
  },
  noticeNeutral: {
    backgroundColor: "#f5f3ec",
    borderWidth: 1,
    borderColor: "#e1d8c8",
  },
  noticeText: {
    color: "#7a4f40",
    fontSize: 14,
    lineHeight: 20,
  },
  card: {
    backgroundColor: "#f9f4ec",
    borderRadius: 26,
    padding: 20,
    borderWidth: 1,
    borderColor: "#efe2d0",
  },
  cardTitle: {
    color: "#16211e",
    fontSize: 24,
    lineHeight: 28,
    fontWeight: "800",
  },
  cardSubtitle: {
    marginTop: 8,
    color: "#66736d",
    fontSize: 14,
    lineHeight: 21,
  },
  cardBody: {
    marginTop: 16,
    gap: 14,
  },
  field: {
    gap: 8,
  },
  fieldLabel: {
    color: "#42514c",
    fontSize: 12,
    fontWeight: "700",
    letterSpacing: 0.8,
    textTransform: "uppercase",
  },
  fieldHint: {
    color: "#7b7d74",
    fontSize: 12,
    lineHeight: 18,
  },
  input: {
    borderWidth: 1,
    borderColor: "#ddd1bf",
    borderRadius: 18,
    backgroundColor: "#fffaf2",
    paddingHorizontal: 14,
    paddingVertical: 13,
    color: "#17211e",
    fontSize: 15,
  },
  textArea: {
    minHeight: 112,
  },
  button: {
    minHeight: 48,
    borderRadius: 18,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 16,
  },
  buttonPrimary: {
    backgroundColor: "#173d37",
  },
  buttonSecondary: {
    backgroundColor: "#fff9f0",
    borderWidth: 1,
    borderColor: "#d6c9b4",
  },
  buttonMuted: {
    opacity: 0.6,
  },
  buttonTextPrimary: {
    color: "#fff8ef",
    fontSize: 14,
    fontWeight: "800",
  },
  buttonTextSecondary: {
    color: "#183a35",
    fontSize: 14,
    fontWeight: "800",
  },
  optionRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
  },
  optionChip: {
    borderRadius: 999,
    paddingHorizontal: 14,
    paddingVertical: 10,
    backgroundColor: "#fffaf2",
    borderWidth: 1,
    borderColor: "#ddd1bf",
  },
  optionChipActive: {
    backgroundColor: "#173d37",
    borderColor: "#173d37",
  },
  optionChipText: {
    color: "#29443f",
    fontSize: 13,
    fontWeight: "700",
  },
  optionChipTextActive: {
    color: "#fff8ef",
  },
  metricsGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 10,
  },
  metricCard: {
    minWidth: "47%",
    flexGrow: 1,
    backgroundColor: "#fff9f1",
    borderRadius: 18,
    borderWidth: 1,
    borderColor: "#eadcc8",
    padding: 14,
  },
  metricLabel: {
    color: "#6f7269",
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 0.8,
    textTransform: "uppercase",
  },
  metricValue: {
    marginTop: 8,
    color: "#18312d",
    fontSize: 16,
    fontWeight: "800",
  },
  projectMeta: {
    color: "#64706a",
    fontSize: 14,
    lineHeight: 22,
  },
  messageCard: {
    borderRadius: 18,
    padding: 14,
    backgroundColor: "#fffaf2",
    borderWidth: 1,
    borderColor: "#eadcc8",
  },
  messageAuthor: {
    color: "#7a7d74",
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 0.8,
    textTransform: "uppercase",
  },
  messageBody: {
    marginTop: 8,
    color: "#273733",
    fontSize: 14,
    lineHeight: 22,
  },
  referenceCard: {
    borderRadius: 18,
    padding: 14,
    backgroundColor: "#fff9f0",
    borderWidth: 1,
    borderColor: "#eadcc8",
  },
  referenceKind: {
    color: "#7b7d74",
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 0.8,
    textTransform: "uppercase",
  },
  referenceTitle: {
    marginTop: 8,
    color: "#17211e",
    fontSize: 15,
    fontWeight: "800",
  },
  referenceBody: {
    marginTop: 6,
    color: "#5f6c66",
    fontSize: 14,
    lineHeight: 21,
  },
  actionStack: {
    gap: 10,
  },
  briefHeadline: {
    color: "#16211e",
    fontSize: 22,
    lineHeight: 27,
    fontWeight: "800",
  },
  briefSummary: {
    color: "#56635d",
    fontSize: 15,
    lineHeight: 23,
  },
  briefStory: {
    color: "#385049",
    fontSize: 14,
    lineHeight: 22,
    padding: 14,
    borderRadius: 18,
    backgroundColor: "#fff8ee",
    borderWidth: 1,
    borderColor: "#eadcc8",
  },
  packageTitle: {
    color: "#16211e",
    fontSize: 20,
    lineHeight: 25,
    fontWeight: "800",
  },
  packageBody: {
    color: "#5f6c66",
    fontSize: 15,
    lineHeight: 23,
  },
  miniSection: {
    borderRadius: 18,
    backgroundColor: "#fff9f0",
    borderWidth: 1,
    borderColor: "#eadcc8",
    padding: 14,
    gap: 8,
  },
  miniSectionTitle: {
    color: "#4e5d57",
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 0.8,
    textTransform: "uppercase",
  },
  miniSectionItem: {
    color: "#243430",
    fontSize: 14,
    lineHeight: 21,
  },
  offerCard: {
    marginTop: 6,
    borderRadius: 18,
    backgroundColor: "#fff8ee",
    borderWidth: 1,
    borderColor: "#eadcc8",
    padding: 14,
    gap: 8,
  },
  offerLabel: {
    color: "#7a7d74",
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 0.8,
    textTransform: "uppercase",
  },
  offerState: {
    color: "#173d37",
    fontSize: 16,
    fontWeight: "800",
    textTransform: "capitalize",
  },
  offerSummary: {
    color: "#53625c",
    fontSize: 14,
    lineHeight: 21,
  },
  emptyText: {
    color: "#68756f",
    fontSize: 14,
    lineHeight: 22,
  },
  twoColumn: {
    gap: 12,
  },
});

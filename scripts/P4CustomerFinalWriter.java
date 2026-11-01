import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Properties;
import java.util.UUID;

/** Fixed two-row customer final/ledger writer. A caller must reserve and gate first. */
class P4CustomerFinalWriter {
    private static final String GUARD = "etl_ai_p4_runtime.write_guard";
    private static final String FENCES = "etl_ai_p4_runtime.fenced_runs";
    private static final String LEDGER = "etl_ai_p4_runtime.batch_ledger";
    private static final String FINAL = "etl_ai_p4_customer.region_counts";

    private static void require(boolean condition) {
        if (!condition) throw new IllegalStateException("fixed P4 publication scope invalid");
    }

    public static void main(String[] args) throws Exception {
        require(args.length == 3 || args.length == 4);
        String run = args[0], scope = args[1], staging = args[2];
        require(UUID.fromString(run).toString().equals(run));
        require(scope.matches("[0-9a-f]{64}"));
        require(staging.matches("stg_[0-9a-f]{32}"));
        boolean fault = args.length == 4 && "ROLLBACK_BEFORE_LEDGER".equals(args[3])
                && "isolated".equals(System.getenv("ETL_AI_P4_TEST_ONLY"));
        boolean hold = args.length == 4 && "HOLD_GUARD_1500".equals(args[3])
                && "isolated".equals(System.getenv("ETL_AI_P4_TEST_ONLY"));
        boolean lostAck = args.length == 4 && "DROP_COMMIT_ACK".equals(args[3])
                && "isolated".equals(System.getenv("ETL_AI_P4_TEST_ONLY"));
        boolean holdAfterFinal = args.length == 4 && "HOLD_AFTER_FINAL_30S".equals(args[3])
                && "isolated".equals(System.getenv("ETL_AI_P4_TEST_ONLY"));
        boolean waitGuard = args.length == 4 && "WAIT_GUARD_MARKER".equals(args[3])
                && "isolated".equals(System.getenv("ETL_AI_P4_TEST_ONLY"));
        require(args.length == 3 || fault || hold || lostAck || holdAfterFinal || waitGuard);
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        require(password != null && !password.isEmpty() && password.length() <= 128);
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_trial_runner");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_CUSTOMER_FINAL_WRITER");
        try (Connection connection = DriverManager.getConnection(
                lostAck ? "jdbc:vertica://ack-proxy:15433/AIServer"
                        : "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setAutoCommit(false);
            boolean commitStarted = false;
            String phase = "guard";
            try {
                if (waitGuard) {
                    System.out.println("P4_GUARD_WAIT_STARTED");
                    System.out.flush();
                }
                try (PreparedStatement guard = connection.prepareStatement(
                        "UPDATE " + GUARD + " SET generation=generation+1 " +
                        "WHERE scope='etl_ai_p4_customer.region_counts'")) {
                    guard.setQueryTimeout(20);
                    guard.execute();
                }
                phase = "guard_count";
                try (PreparedStatement guardExists = connection.prepareStatement(
                        "SELECT COUNT(*) FROM " + GUARD +
                        " WHERE scope='etl_ai_p4_customer.region_counts'")) {
                    guardExists.setQueryTimeout(20);
                    try (ResultSet rows = guardExists.executeQuery()) {
                        require(rows.next() && rows.getLong(1) == 1);
                    }
                }
                phase = "fence_check";
                try (PreparedStatement fenced = connection.prepareStatement(
                        "SELECT COUNT(*) FROM " + FENCES + " WHERE run_id=?")) {
                    fenced.setQueryTimeout(20);
                    fenced.setString(1, run);
                    try (ResultSet rows = fenced.executeQuery()) {
                        require(rows.next());
                        if (rows.getLong(1) != 0) {
                            connection.rollback();
                            System.out.println("{\"status\":\"FENCED\"}");
                            return;
                        }
                    }
                }
                if (hold) Thread.sleep(1500);
                phase = "ledger_check";
                try (PreparedStatement existing = connection.prepareStatement(
                        "SELECT COUNT(*) FROM " + LEDGER +
                        " WHERE batch_key=? OR scope_key=?")) {
                    existing.setQueryTimeout(20);
                    existing.setString(1, run);
                    existing.setString(2, scope);
                    try (ResultSet rows = existing.executeQuery()) {
                        require(rows.next());
                        if (rows.getLong(1) != 0) {
                            connection.rollback();
                            System.out.println("{\"status\":\"ALREADY_PUBLISHED\"}");
                            return;
                        }
                    }
                }
                phase = "source";
                boolean[] seen = new boolean[2];
                try (PreparedStatement source = connection.prepareStatement(
                        "SELECT c0001,c0002 FROM etl_ai_p4_stage." + staging)) {
                    source.setQueryTimeout(20);
                    try (ResultSet rows = source.executeQuery()) {
                        int n = 0;
                        while (rows.next()) {
                            n++;
                            require(n <= 2);
                            String region = rows.getString(1);
                            BigDecimal count = rows.getBigDecimal(2);
                            int index = "北區".equals(region) ? 0 :
                                    "南區".equals(region) ? 1 : -1;
                            require(index >= 0 && !seen[index] && count != null
                                    && count.compareTo(new BigDecimal(index == 0 ? "1" : "2")) == 0);
                            seen[index] = true;
                        }
                        require(n == 2 && seen[0] && seen[1]);
                    }
                }
                phase = "target";
                try (PreparedStatement target = connection.prepareStatement(
                        "INSERT INTO " + FINAL +
                        " (region,n_customers,_etl_batch_key,_etl_run_id,_etl_row_seq) " +
                        "VALUES (?,?,?,?,?)")) {
                    target.setQueryTimeout(20);
                    for (int i = 0; i < 2; i++) {
                        target.setString(1, i == 0 ? "北區" : "南區");
                        target.setLong(2, i + 1);
                        target.setString(3, run);
                        target.setString(4, run);
                        target.setInt(5, i + 1);
                        require(target.executeUpdate() == 1);
                    }
                }
                if (fault) {
                    connection.rollback();
                    System.out.println("{\"status\":\"ROLLED_BACK_BEFORE_LEDGER\"}");
                    return;
                }
                if (holdAfterFinal) {
                    System.out.println("P4_HOLD_AFTER_FINAL_STARTED");
                    System.out.flush();
                    Thread.sleep(30000);
                }
                phase = "ledger_insert";
                try (PreparedStatement ledger = connection.prepareStatement(
                        "INSERT INTO " + LEDGER +
                        " (batch_key,scope_key,run_id,row_count) VALUES (?,?,?,?)")) {
                    ledger.setQueryTimeout(20);
                    ledger.setString(1, run);
                    ledger.setString(2, scope);
                    ledger.setString(3, run);
                    ledger.setInt(4, 2);
                    require(ledger.executeUpdate() == 1);
                }
                commitStarted = true;
                phase = "commit";
                connection.commit();
                System.out.println("{\"status\":\"COMMIT_ACKNOWLEDGED\"}");
            } catch (SQLException | RuntimeException failure) {
                if (!commitStarted) {
                    try { connection.rollback(); } catch (SQLException ignored) { }
                }
                String state = failure instanceof SQLException
                        ? ((SQLException) failure).getSQLState() : "NONE";
                System.err.println("P4_CAUSE=" + failure.getClass().getSimpleName()
                        + " SQLSTATE=" + state + " PHASE=" + phase);
                throw new IllegalStateException("P4 publication outcome UNKNOWN");
            }
        }
    }
}

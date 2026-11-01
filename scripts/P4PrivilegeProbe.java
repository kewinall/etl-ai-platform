import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.Properties;

/** Fixed T01 negative privilege matrix for dedicated P4 trial identities. */
class P4PrivilegeProbe {
    private static final String[][] RUNNER = {
        {"create", "CREATE TABLE etl_ai_p4_synthetic.p4_t01_forbidden (id INT)"},
        {"delete", "DELETE FROM etl_ai_p4_synthetic.copied WHERE _etl_batch_key='p4_t01_forbidden'"},
        {"truncate", "TRUNCATE TABLE etl_ai_p4_synthetic.copied"},
        {"ledger_update", "UPDATE etl_ai_p4_runtime.batch_ledger SET row_count=0 WHERE batch_key='p4_t01_forbidden'"},
        {"p0_read", "SELECT 1 FROM etl_ai_p0_20261028.target_customer_counts LIMIT 1"},
    };
    private static final String[][] VERIFIER = {
        {"final_insert", "INSERT INTO etl_ai_p4_synthetic.copied VALUES ('forbidden',1,'p4_t01_forbidden','p4_t01_forbidden',1)"},
        {"ledger_insert", "INSERT INTO etl_ai_p4_runtime.batch_ledger VALUES ('p4_t01_forbidden','p4_t01_forbidden','p4_t01_forbidden',1)"},
        {"p0_read", "SELECT 1 FROM etl_ai_p0_20261028.target_customer_counts LIMIT 1"},
    };

    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !(args[0].equals("runner") || args[0].equals("verifier"))) {
            throw new IllegalArgumentException("fixed P4 trial role required");
        }
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        if (password == null || !password.matches("[A-Za-z0-9_-]{64}")) {
            throw new IllegalArgumentException("trial credential invalid");
        }
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_trial_" + args[0]);
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_T01_PRIVILEGE_PROBE");
        Class.forName("com.vertica.jdbc.Driver");
        String[][] checks = args[0].equals("runner") ? RUNNER : VERIFIER;
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://127.0.0.1:5433/AIServer", properties)) {
            connection.setAutoCommit(false);
            for (String[] check : checks) {
                try (Statement statement = connection.createStatement()) {
                    statement.setQueryTimeout(20);
                    try {
                        statement.execute(check[1]);
                        throw new IllegalStateException("T01 forbidden operation was allowed: " + check[0]);
                    } catch (SQLException denied) {
                        if (!"42501".equals(denied.getSQLState())) {
                            throw new IllegalStateException("T01 denial SQLSTATE mismatch: " + check[0]
                                    + " / " + denied.getSQLState());
                        }
                    }
                } finally {
                    connection.rollback();
                }
            }
        }
        System.out.println("{\"status\":\"DENIED_42501\",\"role\":\"" + args[0]
                + "\",\"checks\":" + checks.length + "}");
    }
}
